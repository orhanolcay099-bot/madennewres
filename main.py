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
    ("hassasiyet", "Mouse hassasiyeti", "1.0"),
    ("max_adim", "Tek hamle sınırı (px)", "600"),
    ("kare", "Hamle sonrası bekleme (sn)", "0.025"),
]
SADECE_1 = {"sol", "sag", "yukari", "asagi", "kos", "uzak", "yakin", "dongu_bekleme"}
SADECE_2 = {"hassasiyet", "max_adim", "kare"}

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


def en_iyi_eslesme(gri, sablonlar, esik):
    """(puan, merkez_x, merkez_y, w, h, sablon_no) veya None döndürür."""
    en_iyi = None
    for no, (_isim, sablon) in sablonlar:
        sh, sw = sablon.shape[:2]
        if sh > gri.shape[0] or sw > gri.shape[1]:
            continue
        _, puan, _, yer = cv2.minMaxLoc(cv2.matchTemplate(gri, sablon, cv2.TM_CCOEFF_NORMED))
        if puan >= esik and (en_iyi is None or puan > en_iyi[0]):
            en_iyi = (puan, yer[0] + sw // 2, yer[1] + sh // 2, sw, sh, no)
    return en_iyi


def kismi_eslesme(gri, sablonlar, esik):
    """Hedefin bir kısmı kapalıysa üst / sol / sağ parçasını arar."""
    en_iyi = None
    for no, (_isim, t) in sablonlar:
        h, w = t.shape[:2]
        ph, pw = int(h * 0.6), int(w * 0.6)
        for parca, ox, oy in ((t[:ph], 0, (h - ph) // 2),
                              (t[:, :pw], (w - pw) // 2, 0),
                              (t[:, w - pw:], -((w - pw) // 2), 0)):
            if min(parca.shape[:2]) < 16:
                continue
            r = en_iyi_eslesme(gri, [(no, ("", parca))], esik)
            if r and (en_iyi is None or r[0] > en_iyi[0]):
                en_iyi = (r[0], r[1] + ox, r[2] + oy, w, h, no)
    return en_iyi


class Uygulama:
    def __init__(self, kok: tk.Tk):
        self.kok = kok
        kok.title("Maden Yardımcısı v4")
        kok.attributes("-topmost", True)
        kok.geometry("800x680")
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
        if "aktif_hedefler" in kayit:
            self.aktif_hedefler = set(kayit["aktif_hedefler"])
        else:
            self.aktif_hedefler = {p.name for p in self.hedef_dosyalari()}

        # Durum çubuğu önce yerleşir, böylece pencere küçülse de görünür
        self.etiket_durum = ttk.Label(kok, padding=(8, 0, 8, 8))
        self.etiket_durum.pack(side="bottom", fill="x")
        self.menu = ttk.Frame(kok, padding=40)
        self.menu.pack(fill="both", expand=True)
        for yazi, no in (("1. Mod: Yön Tuşları", 1), ("2. Mod: Doğrudan Mouse", 2)):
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
        gizli = SADECE_2 if no == 1 else SADECE_1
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
        veri = {**self.ham_ayarlar(), "alan": self.alan, "merkez": self.merkez, "ot": self.ot.get(), "aktif_hedefler": sorted(self.aktif_hedefler)}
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
        for ad in ("esik", "uzak", "yakin", "bekle", "dongu_bekleme", "hassasiyet", "max_adim", "kare"):
            try:
                sayi[ad] = float(a[ad].replace(",", "."))
            except ValueError:
                raise ValueError(f"Geçersiz sayı: {a[ad]}") from None
            if sayi[ad] < 0:
                raise ValueError("Sayılar negatif olamaz")
        if not 0.5 <= sayi["esik"] <= 0.99:
            raise ValueError("Benzerlik 0.50 - 0.99 olmalı")
        if sayi["hassasiyet"] <= 0 or sayi["max_adim"] < 1:
            raise ValueError("Hassasiyet ve hamle sınırı sıfırdan büyük olmalı")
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
            args=(self.dur, a, sayi, dict(self.alan), yollar, self.mod, self.merkez, self.ot.get())
        )
        self.is_parcacigi.start()

    def dongu(self, dur, a, sayi, alan, yollar, mod, merkez, ot):
        basili = set()

        gecmis = []          # 1. mod: (basılı tuşlar, süre)
        toplam = [0, 0]      # 2. mod: gönderilen mouse hareketi
        son_degisim = [0.0]

        def tuslari_ayarla(istenen, kaydet=True):
            if istenen == basili:
                return
            simdi = time.perf_counter()
            if kaydet and basili:
                gecmis.append((frozenset(basili), simdi - son_degisim[0]))
            son_degisim[0] = simdi
            # Sadece değişen tuşlar bırakılır/basılır; diğerleri basılı kalır
            for t in list(basili - istenen):
                pydirectinput.keyUp(t)
                basili.discard(t)
            # Hızlandırma tuşu yön tuşlarından önce basılır
            for t in sorted(istenen - basili, key=lambda t: t != a["kos"]):
                pydirectinput.keyDown(t)
                basili.add(t)

        def mouse_oynat(x, y):
            ctypes.windll.user32.mouse_event(0x0001, int(x), int(y), 0, 0)  # göreli hareket

        def merkeze_don():
            if mod == 1:
                ters = {a["sol"]: a["sag"], a["sag"]: a["sol"], a["yukari"]: a["asagi"], a["asagi"]: a["yukari"]}
                for tuslar, sure in reversed(gecmis):
                    if dur.is_set():
                        break
                    tuslari_ayarla({ters.get(t, t) for t in tuslar}, False)
                    time.sleep(sure)
                tuslari_ayarla(set(), False)
                gecmis.clear()
            else:
                while any(toplam) and not dur.is_set():
                    lim = int(sayi["max_adim"])
                    x, y = (max(-lim, min(lim, v)) for v in toplam)
                    mouse_oynat(-x, -y)
                    toplam[0] -= x
                    toplam[1] -= y
                    time.sleep(sayi["kare"])

        try:
            sablonlar = []
            for yol in yollar:
                gri = resim_oku(yol, cv2.IMREAD_GRAYSCALE)
                if gri is None:
                    continue
                for o in OLCEK_TABLOSU[a["olcek_modu"]]:
                    r = gri if o == 1.0 else cv2.resize(gri, None, fx=o, fy=o)
                    if min(r.shape[:2]) >= 8:
                        sablonlar.append((len(sablonlar), (yol.name, r)))
            if not sablonlar:
                self.durum_yaz("Hata: Geçerli şablon yok")
                return

            self.durum_yaz("1.5 sn içinde oyuna geç")
            if dur.wait(1.5):
                return

            kilit_hedef = None  # (x, y, şablon no): son görülen yer
            kayip_zamani = None
            with mss.mss() as s:
                m = s.monitors[1]
                mx, my = merkez or (m["left"] + m["width"] // 2, m["top"] + m["height"] // 2)
                carpan, onceki = 1.0, (0, 0)

                while not dur.is_set():
                    gri = cv2.cvtColor(np.array(s.grab(alan)), cv2.COLOR_BGRA2GRAY)
                    bulunan = None
                    if kilit_hedef:
                        # Hızlı yol: önce son konumun çevresinde, aynı şablonu ara
                        kx, ky, no = kilit_hedef
                        sh, sw = sablonlar[no][1][1].shape[:2]
                        x0, y0 = max(0, kx - sw // 2 - 150), max(0, ky - sh // 2 - 150)
                        parca = gri[y0:max(0, ky + sh // 2 + 150), x0:max(0, kx + sw // 2 + 150)]
                        r = en_iyi_eslesme(parca, [sablonlar[no]], sayi["esik"])
                        if r:
                            bulunan = (r[0], r[1] + x0, r[2] + y0, *r[3:])
                    if bulunan is None:
                        bulunan = en_iyi_eslesme(gri, sablonlar, sayi["esik"])

                    if bulunan is None and ot:
                        if kilit_hedef:
                            # Kilitli hedefin hemen çevresinde eşiği biraz düşür
                            x1, y1 = max(0, kx - sw // 2 - 40), max(0, ky - sh // 2 - 40)
                            yakin = gri[y1:max(0, ky + sh // 2 + 40), x1:max(0, kx + sw // 2 + 40)]
                            r = en_iyi_eslesme(yakin, [sablonlar[no]], max(0.5, sayi["esik"] - 0.1))
                            if r:
                                bulunan = (r[0], r[1] + x1, r[2] + y1, *r[3:])
                        if bulunan is None:
                            bulunan = kismi_eslesme(gri, sablonlar, min(0.97, sayi["esik"] + 0.03))

                    if bulunan is None:
                        kilit_hedef = None
                        kayip_zamani = kayip_zamani or time.perf_counter()
                        # Anlık kopmada tuşu kısa süre tut, sonra bırak
                        if time.perf_counter() - kayip_zamani > 0.08:
                            tuslari_ayarla(set())
                        self.durum_yaz("Hedef aranıyor")
                        dur.wait(0.01)
                        continue

                    kayip_zamani = None
                    puan, px, py, w, h, no = bulunan
                    kilit_hedef = (px, py, no)
                    isim = sablonlar[no][1][0]
                    dx, dy = alan["left"] + px - mx, alan["top"] + py - my

                    istenen = set()
                    if mod == 2:
                        tol = max(4, min(w, h) * 0.2)
                        if abs(dx) > tol or abs(dy) > tol:
                            # Hedefi aşıp geri dönüyorsa hamleyi küçült (titreme önleme)
                            if dx * onceki[0] < 0 or dy * onceki[1] < 0:
                                carpan = max(0.4, carpan * 0.85)
                            onceki = (dx, dy)
                            k, lim = sayi["hassasiyet"] * carpan, sayi["max_adim"]
                            hx, hy = (round(max(-lim, min(lim, v * k))) for v in (dx, dy))
                            mouse_oynat(hx, hy)
                            toplam[0] += hx
                            toplam[1] += hy
                            # Hedefin yeni yerini tahmin et
                            kilit_hedef = (round(px - hx / k), round(py - hy / k), no)
                            self.durum_yaz(f"{isim} ({puan:.2f}) mouse")
                            time.sleep(sayi["kare"])
                            continue
                    elif abs(dx) > w * 0.35:
                        istenen.add(a["sag"] if dx > 0 else a["sol"])
                    if mod == 1 and abs(dy) > h * 0.35:
                        istenen.add(a["asagi"] if dy > 0 else a["yukari"])

                    if not istenen:
                        tuslari_ayarla(set())
                        self.durum_yaz(f"Tıklandı ({isim} {puan:.2f})")
                        if a["tik"] == "mouse":
                            pydirectinput.mouseDown()
                            time.sleep(0.04)
                            pydirectinput.mouseUp()
                        else:
                            pydirectinput.keyDown(a["tik"])
                            time.sleep(0.04)
                            pydirectinput.keyUp(a["tik"])
                        dur.wait(sayi["bekle"])
                        merkeze_don()
                        dur.wait(0.05)
                        kilit_hedef, onceki = None, (0, 0)
                        continue

                    uzaklik = max(abs(dx), abs(dy))
                    self.durum_yaz(f"{isim} ({puan:.2f}) -> {uzaklik}px")
                    if uzaklik > sayi["yakin"]:
                        # Uzakta: tuşlar kesintisiz basılı
                        if a["kos"] and uzaklik > sayi["uzak"]:
                            istenen.add(a["kos"])
                        tuslari_ayarla(istenen)
                        time.sleep(sayi["dongu_bekleme"])
                    else:
                        # Yakında: hedefi geçmemek için kısa dokunuş
                        tuslari_ayarla(istenen)
                        time.sleep(max(0.012, uzaklik / 2000))
                        tuslari_ayarla(set())
                        time.sleep(0.015)
        except Exception as hata:
            self.durum_yaz(f"Hata: {hata}")
        finally:
            tuslari_ayarla(set())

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
