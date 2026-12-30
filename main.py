"""Offline oyun için maden yardımcısı (Windows). F8: Başlat/Durdur."""
import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from pathlib import Path

import cv2
import mss
import numpy as np
import pydirectinput
from PIL import Image, ImageTk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

pydirectinput.PAUSE = 0
pydirectinput.FAILSAFE = False

KLASOR = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
HEDEFLER_KLASORU = KLASOR / "hedefler"
HEDEFLER_KLASORU.mkdir(parents=True, exist_ok=True)
AYAR_DOSYASI = KLASOR / "ayarlar.json"
ESKI_SEKIL = KLASOR / "sekil.png"
UZANTILAR = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

ALANLAR = [
    ("sol", "Sola bak", "left"),
    ("sag", "Sağa bak", "right"),
    ("yukari", "Yukarı bak", "up"),
    ("asagi", "Aşağı bak", "down"),
    ("tik", "Tıklama (mouse/tuş)", "mouse"),
    ("kos", "Hızlandırma (boş=kapalı)", "shift"),
    ("esik", "Benzerlik (0.50-0.99)", "0.78"),
    ("uzak", "Shift mesafesi (px)", "150"),
    ("yakin", "Hassas bölge (px)", "70"),
    ("bekle", "Tık sonrası bekleme (sn)", "0.25"),
    ("dongu_bekleme", "Tur bekleme (sn)", "0.001"),
    ("olcek_modu", "Ölçek (1x / hizli / genis)", "1x"),
    ("guc", "Hamle oranı (0.3-1.0)", "0.7"),
    ("adim", "Tek hamle sınırı (px)", "250"),
    ("bekle_kare", "Hamle sonrası bekleme (sn)", "0.05"),
]
SADECE_1 = {"sol", "sag", "yukari", "asagi", "kos", "uzak", "yakin", "dongu_bekleme"}
SADECE_2 = {"guc", "adim", "bekle_kare"}

OLCEK_TABLOSU = {
    "1x": (1.0,),
    "hizli": (1.0, 0.9, 1.1),
    "genis": (1.0, 0.85, 1.15, 0.7, 1.3),
}


def resim_oku(yol: Path, mod=cv2.IMREAD_COLOR):
    try:
        return cv2.imdecode(np.fromfile(str(yol), dtype=np.uint8), mod)
    except (OSError, cv2.error):
        return None


def hazirla(bgr):
    """Hedefi öğrenir: gri şablon, renk imzası ve kendine uygun benzerlik eşiği."""
    gri = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    h, w = gri.shape
    zemin = cv2.copyMakeBorder(gri, 8, 8, 8, 8, cv2.BORDER_REPLICATE)
    denemeler = [cv2.GaussianBlur(zemin, (3, 3), 0), cv2.convertScaleAbs(zemin, alpha=0.85, beta=10),
                 cv2.resize(zemin, None, fx=0.96, fy=0.96)]
    puanlar = [cv2.matchTemplate(d, gri, cv2.TM_CCOEFF_NORMED).max()
               for d in denemeler if d.shape[0] >= h and d.shape[1] >= w]
    esik = float(np.clip(min(puanlar) - 0.08, 0.66, 0.84))
    return {"gri": gri, "renk": renk(bgr), "esik": esik}


def renk(bgr):
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    return np.median(lab[..., 1:].reshape(-1, 2), axis=0)


def blok_puani(parca, sablon):
    """3x3 bloktan en iyi 5'inin ortalaması: ot bazı blokları kapatsa da tanır."""
    h, w = sablon.shape
    puanlar = []
    for i in range(3):
        for j in range(3):
            dilim = (slice(i * h // 3, (i + 1) * h // 3), slice(j * w // 3, (j + 1) * w // 3))
            puanlar.append(float(cv2.matchTemplate(parca[dilim], sablon[dilim], cv2.TM_CCOEFF_NORMED)[0, 0]))
    return float(np.mean(sorted(puanlar)[-5:]))


def adaylar(bgr, gri, sablonlar, esik, ot):
    """Doğrulanmış tüm adaylar: (puan, x, y, w, h, şablon no)."""
    sonuc = []
    for no, t in enumerate(sablonlar):
        T = t["gri"]
        h, w = T.shape
        if h > gri.shape[0] or w > gri.shape[1]:
            continue
        sinir = esik or t["esik"]
        parcalar = [(T, 0, 0)]
        if ot and min(h, w) >= 27:
            ph, pw = int(h * .6), int(w * .6)
            parcalar += [(T[:ph], 0, 0), (T[:, :pw], 0, 0), (T[:, w - pw:], w - pw, 0)]
        for parca, ox, oy in parcalar:
            harita = cv2.matchTemplate(gri, parca, cv2.TM_CCOEFF_NORMED)
            for _ in range(3):
                _, p, _, (x, y) = cv2.minMaxLoc(harita)
                if p < sinir - 0.1:
                    break
                cv2.rectangle(harita, (x - w // 2, y - h // 2), (x + w // 2, y + h // 2), -1.0, -1)
                x, y = x - ox, y - oy
                if x < 0 or y < 0 or x + w > gri.shape[1] or y + h > gri.shape[0]:
                    continue
                kesit = gri[y:y + h, x:x + w]
                puan = float(cv2.matchTemplate(kesit, T, cv2.TM_CCOEFF_NORMED)[0, 0])
                if ot and puan < sinir:
                    puan = blok_puani(kesit, T) - 0.02
                if puan >= sinir and np.linalg.norm(renk(bgr[y:y + h, x:x + w]) - t["renk"]) < 18:
                    sonuc.append((puan, x + w // 2, y + h // 2, w, h, no))
    return sonuc


class Uygulama:
    def __init__(self, kok: tk.Tk):
        self.kok = kok
        kok.title("Maden Yardımcısı v6")
        kok.attributes("-topmost", True)
        kok.geometry("820x720")
        kok.protocol("WM_DELETE_WINDOW", self.kapat)

        self.dur = threading.Event()
        self.is_parcacigi = None
        self.f8_onceki = False
        self.durum_metni = "Hazır"
        self.onizlemeler = []
        self.secili_dosya = None

        kayit = {}
        try:
            kayit = json.loads(AYAR_DOSYASI.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

        if ESKI_SEKIL.exists() and not any(HEDEFLER_KLASORU.iterdir()):
            (HEDEFLER_KLASORU / "hedef_001.png").write_bytes(ESKI_SEKIL.read_bytes())

        self.alan = kayit.get("alan")
        self.merkez = kayit.get("merkez")
        self.mod = 1
        self.ot = tk.BooleanVar(value=kayit.get("ot", True))
        self.oto = tk.BooleanVar(value=kayit.get("oto", True))
        if "aktif_hedefler" in kayit:
            self.aktif_hedefler = set(kayit["aktif_hedefler"])
        else:
            self.aktif_hedefler = {p.name for p in self.hedef_dosyalari()}

        # Durum çubuğu önce yerleşir, böylece pencere küçülse de görünür
        self.etiket_durum = ttk.Label(kok, padding=(8, 0, 8, 8))
        self.etiket_durum.pack(side="bottom", fill="x")
        self.menu = ttk.Frame(kok, padding=40)
        self.menu.pack(fill="both", expand=True)
        for yazi, no in (("1. Mod: Yön Tuşları", 1), ("2. Mod: Doğrudan Mouse", 2),
                         ("3. Mod: Akıllı Yön Tuşları", 3)):
            ttk.Button(self.menu, text=yazi, command=lambda n=no: self.mod_ac(n)).pack(fill="x", pady=10, ipady=20)
        ana = self.ana = ttk.Frame(kok, padding=8)

        sol = ttk.LabelFrame(ana, text="Kontroller & Hız", padding=8)
        sol.pack(side="left", fill="y", padx=(0, 8))
        self.giris, self.satirlar = {}, {}
        for i, (ad, etiket, varsayilan) in enumerate(ALANLAR):
            yazi = ttk.Label(sol, text=etiket)
            yazi.grid(row=i, column=0, sticky="w", pady=2)
            deger = str(kayit.get(ad, varsayilan))
            if ad == "olcek_modu":
                e = ttk.Combobox(sol, values=list(OLCEK_TABLOSU), width=11, state="readonly")
                e.set(deger if deger in OLCEK_TABLOSU else "1x")
            else:
                e = ttk.Entry(sol, width=14)
                e.insert(0, deger)
            e.grid(row=i, column=1, sticky="e", padx=(6, 0), pady=2)
            self.giris[ad] = e
            self.satirlar[ad] = (yazi, e)

        dugmeler = [
            ("Tarama Alanı Seç", lambda: self.secim_baslat("alan")),
            ("⊕ Merkez Nokta İşaretle", lambda: self.secim_baslat("merkez")),
            ("Ayarları Kaydet", self.ayar_kaydet),
            ("Başlat / Durdur (F8)", self.degistir),
            ("← Geri (Ana Menü)", self.menuye_don),
        ]
        for i, (yazi, komut) in enumerate(dugmeler, start=len(ALANLAR)):
            ttk.Button(sol, text=yazi, command=komut).grid(row=i, column=0, columnspan=2, sticky="ew", pady=2)
        self.lbl_alan = ttk.Label(sol, text=self.alan_ozeti(), wraplength=240)
        self.lbl_alan.grid(row=len(ALANLAR) + len(dugmeler), column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Checkbutton(sol, text="Otomatik benzerlik", variable=self.oto).grid(
            row=len(ALANLAR) + len(dugmeler) + 2, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(sol, text="Ot/çimen toleransı", variable=self.ot).grid(
            row=len(ALANLAR) + len(dugmeler) + 1, column=0, columnspan=2, sticky="w")

        sag = ttk.LabelFrame(ana, text="Hedef Resimleri", padding=8)
        sag.pack(side="right", fill="both", expand=True)
        satir = ttk.Frame(sag)
        satir.pack(fill="x", pady=(0, 6))
        for yazi, komut in [
            ("Resim Ekle", self.dosyadan_ekle),
            ("Ekrandan Seç", lambda: self.secim_baslat("hedef")),
            ("Aç / Kapat", self.secili_ac_kapat),
            ("Sil", self.secili_sil),
            ("Klasör", lambda: os.startfile(str(HEDEFLER_KLASORU))),
        ]:
            ttk.Button(satir, text=yazi, command=komut, width=12).pack(side="left", padx=(0, 4))

        self.tuval = tk.Canvas(sag, highlightthickness=0)
        kaydirma = ttk.Scrollbar(sag, orient="vertical", command=self.tuval.yview)
        self.liste = ttk.Frame(self.tuval)
        self.liste.bind("<Configure>", lambda _e: self.tuval.configure(scrollregion=self.tuval.bbox("all")))
        self.tuval.create_window((0, 0), window=self.liste, anchor="nw")
        self.tuval.configure(yscrollcommand=kaydirma.set)
        self.tuval.pack(side="left", fill="both", expand=True)
        kaydirma.pack(side="right", fill="y")
        kok.bind_all("<MouseWheel>", lambda e: self.tuval.yview_scroll(-e.delta // 120, "units"))

        self.hedefleri_yenile()
        self.izle()

    def mod_ac(self, no):
        self.mod = no
        gizli = {1: SADECE_2, 2: SADECE_1,
                 3: (SADECE_1 | SADECE_2) - {"sol", "sag", "yukari", "asagi", "guc", "bekle_kare"}}[no]
        for ad, widgetlar in self.satirlar.items():
            for w in widgetlar:
                w.grid_remove() if ad in gizli else w.grid()
        self.menu.pack_forget()
        self.ana.pack(fill="both", expand=True)
        self.durum_yaz(f"{no}. mod hazır")

    def menuye_don(self):
        self.dur.set()
        self.ana.pack_forget()
        self.menu.pack(fill="both", expand=True)
        self.durum_yaz("Mod seç")

    # ---------- hedef listesi ----------
    def hedef_dosyalari(self):
        return sorted(
            (p for p in HEDEFLER_KLASORU.iterdir() if p.is_file() and p.suffix.lower() in UZANTILAR),
            key=lambda p: p.name.lower(),
        )

    def hedefleri_yenile(self):
        for w in self.liste.winfo_children():
            w.destroy()
        self.onizlemeler.clear()
        for yol in self.hedef_dosyalari():
            cerceve = ttk.Frame(self.liste, relief="groove", borderwidth=1, padding=4)
            cerceve.pack(fill="x", pady=3)
            parcalar = [cerceve]
            boyut = "okunamadı"
            img = resim_oku(yol)
            if img is not None:
                boyut = f"{img.shape[1]}x{img.shape[0]} px"
                pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
                pil.thumbnail((64, 64))
                foto = ImageTk.PhotoImage(pil)
                self.onizlemeler.append(foto)
                parcalar.append(ttk.Label(cerceve, image=foto))
                parcalar[-1].pack(side="left", padx=(0, 8))
            durum = "AKTİF" if yol.name in self.aktif_hedefler else "PASİF"
            isaret = "▶ " if yol.name == self.secili_dosya else ""
            parcalar.append(ttk.Label(cerceve, text=f"{isaret}{yol.name}  [{durum}]\n{boyut}"))
            parcalar[-1].pack(side="left")
            for w in parcalar:
                w.bind("<Button-1>", lambda _e, ad=yol.name: self.satir_sec(ad))

    def satir_sec(self, ad):
        self.secili_dosya = ad
        self.hedefleri_yenile()

    def dosyadan_ekle(self):
        masaustu = Path.home() / "Desktop"
        if not masaustu.exists():
            masaustu = Path.home() / "OneDrive" / "Desktop"
        yollar = filedialog.askopenfilenames(
            parent=self.kok, title="Hedef resimlerini seç", initialdir=str(masaustu),
            filetypes=[("Resimler", "*.png *.jpg *.jpeg *.webp *.bmp")],
        )
        eklenen = 0
        for kaynak in map(Path, yollar):
            if kaynak.suffix.lower() not in UZANTILAR or resim_oku(kaynak) is None:
                continue
            hedef = HEDEFLER_KLASORU / kaynak.name
            sayac = 1
            while hedef.exists():
                hedef = HEDEFLER_KLASORU / f"{kaynak.stem}_{sayac}{kaynak.suffix}"
                sayac += 1
            hedef.write_bytes(kaynak.read_bytes())
            self.aktif_hedefler.add(hedef.name)
            self.secili_dosya = hedef.name
            eklenen += 1
        if yollar:
            self.hedefleri_yenile()
            self.ayar_kaydet()
            self.durum_yaz(f"{eklenen}/{len(yollar)} resim eklendi")

    def secili_ac_kapat(self):
        if not self.secili_dosya:
            self.durum_yaz("Önce listeden bir hedef seç")
            return
        self.aktif_hedefler ^= {self.secili_dosya}
        self.hedefleri_yenile()
        self.ayar_kaydet()

    def secili_sil(self):
        ad = self.secili_dosya
        if not ad:
            self.durum_yaz("Önce listeden bir hedef seç")
            return
        if not messagebox.askyesno("Sil", f"{ad} silinsin mi?", parent=self.kok):
            return
        (HEDEFLER_KLASORU / ad).unlink(missing_ok=True)
        self.aktif_hedefler.discard(ad)
        self.secili_dosya = None
        self.hedefleri_yenile()
        self.ayar_kaydet()
        self.durum_yaz("Hedef silindi")

    # ---------- ayarlar ----------
    def durum_yaz(self, metin):
        self.durum_metni = metin

    def alan_ozeti(self):
        a = self.alan
        alan = f"Alan: {a['width']}x{a['height']} ({a['left']}, {a['top']})" if a else "Alan: Seçilmedi"
        return alan + f"\nMerkez: {tuple(self.merkez) if self.merkez else 'ekran ortası'}"

    def ham_ayarlar(self):
        return {ad: w.get().strip().lower() for ad, w in self.giris.items()}

    def ayar_kaydet(self):
        veri = {**self.ham_ayarlar(), "alan": self.alan, "merkez": self.merkez, "ot": self.ot.get(), "oto": self.oto.get(), "aktif_hedefler": sorted(self.aktif_hedefler)}
        try:
            AYAR_DOSYASI.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
            self.durum_yaz("Ayarlar kaydedildi")
        except OSError as hata:
            self.durum_yaz(f"Kaydedilemedi: {hata}")

    def ayarlari_oku(self):
        a = self.ham_ayarlar()
        for ad in ("sol", "sag", "yukari", "asagi", "tik", "kos"):
            bos_olur = ad == "kos" and not a[ad]
            fare = ad == "tik" and a[ad] == "mouse"
            if not (bos_olur or fare or a[ad] in pydirectinput.KEYBOARD_MAPPING):
                raise ValueError(f"Geçersiz tuş: {a[ad]}")
        sayi = {}
        for ad in ("esik", "uzak", "yakin", "bekle", "dongu_bekleme", "guc", "adim", "bekle_kare"):
            try:
                sayi[ad] = float(a[ad].replace(",", "."))
            except ValueError:
                raise ValueError(f"Geçersiz sayı: {a[ad]}") from None
            if sayi[ad] < 0:
                raise ValueError("Sayılar negatif olamaz")
        if not 0.5 <= sayi["esik"] <= 0.99:
            raise ValueError("Benzerlik 0.50 - 0.99 olmalı")
        if not 0 < sayi["guc"] <= 1 or sayi["adim"] < 20:
            raise ValueError("Hamle oranı 0-1, hamle sınırı en az 20 olmalı")
        return a, sayi

    # ---------- ekran seçimi ----------
    def secim_baslat(self, tur):
        self.dur.set()
        self.kok.withdraw()
        self.kok.after(1200, lambda: self.secim_penceresi(tur))

    def secim_penceresi(self, tur):
        with mss.mss() as s:
            m = s.monitors[1]
            ham = np.array(s.grab(m))[:, :, :3].copy()
        ust = tk.Toplevel(self.kok)
        ust.geometry(f"{m['width']}x{m['height']}+{m['left']}+{m['top']}")
        ust.overrideredirect(True)
        ust.attributes("-topmost", True)
        foto = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(ham, cv2.COLOR_BGR2RGB)))
        tuval = tk.Canvas(ust, highlightthickness=0, cursor="cross")
        tuval.pack(fill="both", expand=True)
        tuval.create_image(0, 0, image=foto, anchor="nw")
        tuval.foto = foto
        bas = []

        def kapat(_=None):
            ust.destroy()
            self.kok.deiconify()

        def basildi(o):
            bas[:] = [o.x, o.y]
            tuval.delete("k")
            tuval.create_rectangle(o.x, o.y, o.x, o.y, outline="#ff2e2e", width=2, tags="k")

        def surukle(o):
            if bas:
                tuval.coords("k", bas[0], bas[1], o.x, o.y)

        def birakildi(o):
            if not bas:
                return
            x1, x2 = sorted((bas[0], max(0, min(o.x, m["width"]))))
            y1, y2 = sorted((bas[1], max(0, min(o.y, m["height"]))))
            kapat()
            if tur == "merkez":
                self.merkez = [m["left"] + o.x, m["top"] + o.y]
                self.lbl_alan.config(text=self.alan_ozeti())
                self.ayar_kaydet()
                return
            if x2 - x1 <= 5 or y2 - y1 <= 5:
                return
            if tur == "hedef":
                ok, buf = cv2.imencode(".png", ham[y1:y2, x1:x2])
                if ok:
                    isim = f"hedef_{int(time.time() * 1000)}.png"
                    buf.tofile(str(HEDEFLER_KLASORU / isim))
                    self.aktif_hedefler.add(isim)
                    self.secili_dosya = isim
                    self.hedefleri_yenile()
            else:
                self.alan = {"left": m["left"] + x1, "top": m["top"] + y1, "width": x2 - x1, "height": y2 - y1}
                self.lbl_alan.config(text=self.alan_ozeti())
            self.ayar_kaydet()

        tuval.bind("<Button-1>", basildi)
        tuval.bind("<B1-Motion>", surukle)
        tuval.bind("<ButtonRelease-1>", birakildi)
        ust.bind("<Escape>", kapat)
        ust.focus_force()

    # ---------- çalışma ----------
    def calisiyor_mu(self):
        return self.is_parcacigi is not None and self.is_parcacigi.is_alive()

    def degistir(self):
        if not self.ana.winfo_ismapped() and not self.calisiyor_mu():
            self.durum_yaz("Önce bir mod seç")
            return
        if self.calisiyor_mu():
            self.dur.set()
            self.durum_yaz("Durduruldu")
            return
        try:
            a, sayi = self.ayarlari_oku()
            if not self.alan:
                raise ValueError("Önce tarama alanı seç")
            yollar = [p for p in self.hedef_dosyalari() if p.name in self.aktif_hedefler]
            if not yollar:
                raise ValueError("En az 1 aktif hedef resim ekle")
        except ValueError as hata:
            self.durum_yaz(str(hata))
            return
        self.ayar_kaydet()
        self.dur = threading.Event()
        self.is_parcacigi = threading.Thread(
            target=self.dongu, daemon=True,
            args=(self.dur, a, sayi, dict(self.alan), yollar, self.mod, self.merkez, self.ot.get(), self.oto.get())
        )
        self.is_parcacigi.start()

    def dongu(self, dur, a, sayi, alan, yollar, mod, merkez, ot, oto):
        basili, gecmis = set(), []
        toplam = [0, 0]
        t0 = [0.0]

        def tuslar(istenen, kaydet=True):
            if istenen == basili:
                return
            simdi = time.perf_counter()
            if kaydet and basili:
                gecmis.append((frozenset(basili), simdi - t0[0]))
            t0[0] = simdi
            for t in list(basili - istenen):
                pydirectinput.keyUp(t)
                basili.discard(t)
            for t in sorted(istenen - basili, key=lambda t: t != a["kos"]):
                pydirectinput.keyDown(t)
                basili.add(t)

        def oynat(x, y):
            ctypes.windll.user32.mouse_event(0x0001, int(x), int(y), 0, 0)
            toplam[0] += int(x)
            toplam[1] += int(y)

        def merkeze_don():
            tuslar(set())
            ters = {a["sol"]: a["sag"], a["sag"]: a["sol"], a["yukari"]: a["asagi"], a["asagi"]: a["yukari"]}
            for grup, sure in reversed(gecmis):
                if dur.is_set():
                    break
                tuslar({ters.get(t, t) for t in grup}, False)
                time.sleep(sure)
            tuslar(set(), False)
            gecmis.clear()
            while any(toplam) and not dur.is_set():
                x, y = (max(-150, min(150, v)) for v in toplam)
                oynat(-x, -y)
                time.sleep(0.012)

        try:
            sablonlar = []
            for yol in yollar:
                img = resim_oku(yol)
                if img is None:
                    continue
                for o in sorted(set(OLCEK_TABLOSU[a["olcek_modu"]]) | {0.93, 1.07}):
                    r = img if o == 1.0 else cv2.resize(img, None, fx=o, fy=o)
                    if min(r.shape[:2]) >= 12:
                        sablonlar.append(hazirla(r))
            if not sablonlar:
                self.durum_yaz("Hata: hedef resmi çok küçük veya okunamıyor")
                return
            self.durum_yaz("1.5 sn içinde oyuna geç")
            if dur.wait(1.5):
                return

            esik = None if oto else sayi["esik"]
            with mss.mss() as s:
                m = s.monitors[1]
                mx, my = merkez or (m["left"] + m["width"] // 2, m["top"] + m["height"] // 2)
                cx, cy = mx - alan["left"], my - alan["top"]
                kazanc = None          # mouse birimi başına ekran pikseli (x, y)
                takip = None           # beklenen konum (x, y)
                son_gorulme, hamle, onay, onceki = 0.0, 0, 0, None
                basla = 0.0

                buyuk = max(max(t["gri"].shape) for t in sablonlar)
                hiz = [1200.0, 1200.0]   # 3. mod: px/sn (yüksek başlar, ölçtükçe öğrenir)

                def bul(yer=None, yaricap=0):
                    bgr = np.array(s.grab(alan))[:, :, :3].copy()
                    x0 = y0 = 0
                    if yer:
                        pay = yaricap + buyuk
                        x0 = max(0, min(int(yer[0]) - pay, bgr.shape[1] - 1))
                        y0 = max(0, min(int(yer[1]) - pay, bgr.shape[0] - 1))
                        bgr = bgr[y0:max(1, int(yer[1]) + pay), x0:max(1, int(yer[0]) + pay)].copy()
                    bulunan = adaylar(bgr, cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), sablonlar, esik, ot)
                    return [(p, x + x0, y + y0, w, h, no) for p, x, y, w, h, no in bulunan]

                def en_yakin(liste, x, y, yaricap):
                    liste = [c for c in liste if abs(c[1] - x) <= yaricap and abs(c[2] - y) <= yaricap]
                    return min(liste, key=lambda c: (c[1] - x) ** 2 + (c[2] - y) ** 2 - c[0] * 400, default=None)

                def kalibre(c):
                    # Küçük bir deneme hamlesiyle hedefin kaç piksel kaydığını ölç
                    for adim in (30, 80, 160):
                        sx = adim if c[1] >= cx else -adim
                        sy = adim if c[2] >= cy else -adim
                        oynat(sx, sy)
                        time.sleep(0.15)
                        yeni = en_yakin(bul(), c[1], c[2], adim * 4)
                        if yeni:
                            kx, ky = (c[1] - yeni[1]) / sx, (c[2] - yeni[2]) / sy
                            if 0.05 < kx < 20 and 0.05 < ky < 20:
                                return [kx, ky], yeni
                        oynat(-sx, -sy)
                        time.sleep(0.15)
                    return None, None

                while not dur.is_set():
                    if takip:
                        yaricap = 250 if mod == 3 else max(80, int(sayi["adim"]) // 3)
                        c = en_yakin(bul(takip, yaricap), *takip, yaricap)
                    else:
                        c = en_yakin(bul(), cx, cy, 100000)

                    if c is None:
                        tuslar(set())      # görmeden asla hareket etme
                        onay = 0
                        if takip and time.perf_counter() - son_gorulme > 0.6:
                            merkeze_don()
                            takip = None
                        self.durum_yaz("Hedef aranıyor")
                        dur.wait(0.02)
                        continue

                    puan, px, py, w, h, _no = c
                    son_gorulme = time.perf_counter()
                    if takip is None:
                        takip, hamle, onay, onceki = (px, py), 0, 0, None
                        basla = son_gorulme
                        continue           # ikinci karede de görülmeden başlama
                    takip = (px, py)
                    dx, dy = px - cx, py - cy
                    tol = max(5, min(w, h) * 0.22)

                    if abs(dx) <= tol and abs(dy) <= tol:
                        tuslar(set())
                        onay += 1
                        if onay < 2:
                            time.sleep(0.02)
                            continue
                        if a["tik"] == "mouse":
                            pydirectinput.mouseDown()
                            time.sleep(0.05)
                            pydirectinput.mouseUp()
                        else:
                            pydirectinput.keyDown(a["tik"])
                            time.sleep(0.05)
                            pydirectinput.keyUp(a["tik"])
                        self.durum_yaz(f"Tıklandı ({puan:.2f})")
                        dur.wait(sayi["bekle"])
                        merkeze_don()
                        dur.wait(0.1)
                        takip = None
                        continue

                    onay = 0
                    hamle += 1
                    # ulaşılamıyor: mouse modunda 30 hamle, klavyede 8 saniye
                    if (hamle > 30 if mod != 1 else son_gorulme - basla > 8):
                        merkeze_don()
                        takip = None
                        dur.wait(0.3)
                        continue
                    self.durum_yaz(f"Hedefe gidiliyor ({puan:.2f}) {max(abs(dx), abs(dy))}px")

                    if mod == 2:
                        if kazanc is None:
                            kazanc, yeni = kalibre(c)
                            if kazanc is None:
                                merkeze_don()
                                self.durum_yaz("Kalibrasyon olmadı: hedef net görünürken tekrar başlat")
                                return
                            takip = (yeni[1], yeni[2])
                            continue
                        if onceki:         # gerçek kaymaya göre hassasiyeti düzelt
                            for i, (eski, simdi, giden) in enumerate(zip(onceki[0], (px, py), onceki[1])):
                                if abs(giden) >= 15:
                                    olculen = (eski - simdi) / giden
                                    if 0.6 < olculen / kazanc[i] < 1.6:
                                        kazanc[i] = 0.7 * kazanc[i] + 0.3 * olculen
                        sinir = sayi["adim"]
                        gx, gy = (round(max(-sinir, min(sinir, d * sayi["guc"])) / k)
                                  for d, k in zip((dx, dy), kazanc))
                        onceki = ((px, py), (gx, gy))
                        oynat(gx, gy)
                        takip = (px - gx * kazanc[0], py - gy * kazanc[1])
                        time.sleep(sayi["bekle_kare"])
                    elif mod == 3:
                        fark, sure, tus = (dx, dy), [0.0, 0.0], [None, None]
                        adlar = (("sol", "sag"), ("yukari", "asagi"))
                        for i in (0, 1):
                            if abs(fark[i]) > tol:
                                tus[i] = a[adlar[i][fark[i] > 0]]
                                yol = min(abs(fark[i]), 220) * sayi["guc"]
                                sure[i] = float(np.clip(yol / hiz[i], 0.012, 0.5))
                        if onceki:       # önceki hamle hedefi aştıysa yavaşla
                            for i in (0, 1):
                                if onceki[i] * fark[i] < 0:
                                    hiz[i] = min(6000.0, hiz[i] * 1.4)
                        onceki = fark
                        basla_t = time.perf_counter()
                        tuslar({t for t in tus if t})
                        for i in sorted((0, 1), key=lambda i: sure[i]):
                            if tus[i]:
                                time.sleep(max(0, basla_t + sure[i] - time.perf_counter()))
                                tuslar(basili - {tus[i]})
                        time.sleep(sayi["bekle_kare"])
                        yeni = en_yakin(bul(takip, 250), px, py, 250)
                        if yeni:         # gerçek kaymadan hızı öğren
                            for i in (0, 1):
                                kayma = (fark[i] - (yeni[1 + i] - (cx, cy)[i])) * np.sign(fark[i])
                                if tus[i] and kayma > 3:
                                    olculen = float(np.clip(kayma / sure[i], hiz[i] * 0.5, hiz[i] * 2))
                                    hiz[i] = float(np.clip(0.4 * hiz[i] + 0.6 * olculen, 50, 6000))
                            takip = (yeni[1], yeni[2])
                    else:
                        istenen = set()
                        if abs(dx) > tol:
                            istenen.add(a["sag"] if dx > 0 else a["sol"])
                        if abs(dy) > tol:
                            istenen.add(a["asagi"] if dy > 0 else a["yukari"])
                        uzaklik = max(abs(dx), abs(dy))
                        if uzaklik > sayi["yakin"]:
                            if a["kos"] and uzaklik > sayi["uzak"]:
                                istenen.add(a["kos"])
                            tuslar(istenen)
                            time.sleep(sayi["dongu_bekleme"])
                        else:
                            tuslar(istenen)
                            time.sleep(max(0.012, uzaklik / 2500))
                            tuslar(set())
                            time.sleep(0.03)
        except Exception as hata:
            self.durum_yaz(f"Hata: {hata}")
        finally:
            tuslar(set())

    def izle(self):
        basili = bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)
        if basili and not self.f8_onceki:
            self.degistir()
        self.f8_onceki = basili
        self.etiket_durum.config(text=self.durum_metni)
        self.kok.after(35, self.izle)

    def kapat(self):
        # Tuşlar basılı kalmasın diye döngünün bitmesini bekle
        self.dur.set()
        if self.calisiyor_mu():
            self.is_parcacigi.join(timeout=1)
        self.ayar_kaydet()
        self.kok.destroy()


if __name__ == "__main__":
    kok = tk.Tk()
    Uygulama(kok)
    kok.mainloop()
