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


def uygulama_klasoru() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


KLASOR = uygulama_klasoru()
HEDEFLER_KLASORU = KLASOR / "hedefler"
HEDEFLER_KLASORU.mkdir(parents=True, exist_ok=True)
AYAR_DOSYASI = KLASOR / "ayarlar.json"
ESKI_SEKIL = KLASOR / "sekil.png"

ALANLAR = [
    ("sol", "Sola bak", "left"),
    ("sag", "Sağa bak", "right"),
    ("yukari", "Yukarı bak", "up"),
    ("asagi", "Aşağı bak", "down"),
    ("tik", "Tıklama (mouse/tuş)", "mouse"),
    ("kos", "Hızlandırma tuşu", "shift"),
    ("esik", "Benzerlik (0.50-0.99)", "0.78"),
    ("uzak", "Shift mesafesi (px)", "200"),
    ("bekle", "Tık sonrası bekleme (sn)", "0.25"),
    ("max_basma", "Max basılı tutma (sn)", "0.35"),
    ("dongu_bekleme", "Tur bekleme (sn)", "0.005"),
    ("olcek_modu", "Ölçek (1x / hizli / genis)", "1x"),
]

OLCEK_TABLOSU = {
    "1x": (1.0,),
    "hizli": (1.0, 0.9, 1.1),
    "genis": (1.0, 0.85, 1.15, 0.7, 1.3),
}


def gri_oku(yol: Path):
    if not yol.exists():
        return None
    veri = np.fromfile(str(yol), dtype=np.uint8)
    img = cv2.imdecode(veri, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    if img.ndim == 3:
        if img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        else:
            img = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return img


def bgr_oku(yol: Path):
    veri = np.fromfile(str(yol), dtype=np.uint8)
    img = cv2.imdecode(veri, cv2.IMREAD_COLOR)
    return img


class Uygulama:
    def __init__(self, kok: tk.Tk):
        self.kok = kok
        self.kok.title("Maden Yardımcısı v2 (Hızlı + Çoklu Hedef)")
        self.kok.attributes("-topmost", True)
        self.kok.geometry("660x540")

        self.calisiyor = False
        self.f8_onceki = False
        self.durum_metni = "Hazır"
        self.kilit = threading.Lock()
        self.onizleme_referanslari = []

        kayit = {}
        if AYAR_DOSYASI.exists():
            try:
                kayit = json.loads(AYAR_DOSYASI.read_text(encoding="utf-8"))
            except Exception:
                kayit = {}

        # Eski tekil sekil.png varsa hedeflere taşı
        if ESKI_SEKIL.exists() and not any(HEDEFLER_KLASORU.iterdir()):
            hedef_ilk = HEDEFLER_KLASORU / "hedef_001.png"
            try:
                hedef_ilk.write_bytes(ESKI_SEKIL.read_bytes())
            except Exception:
                pass

        self.alan = kayit.get("alan")
        self.aktif_hedefler = set(kayit.get("aktif_hedefler", []))

        ana = ttk.Frame(kok, padding=8)
        ana.pack(fill="both", expand=True)

        sol_panel = ttk.LabelFrame(ana, text="Kontroller & Hız", padding=8)
        sol_panel.pack(side="left", fill="y", padx=(0, 8))

        self.giris = {}
        for i, (ad, etiket, varsayilan) in enumerate(ALANLAR):
            ttk.Label(sol_panel, text=etiket).grid(row=i, column=0, sticky="w", pady=2)
            deger = str(kayit.get(ad, varsayilan))
            if ad == "olcek_modu":
                kutucuk = ttk.Combobox(sol_panel, values=list(OLCEK_TABLOSU.keys()), width=11, state="readonly")
                kutucuk.set(deger if deger in OLCEK_TABLOSU else "1x")
                kutucuk.grid(row=i, column=1, sticky="e", padx=(6, 0), pady=2)
                self.giris[ad] = kutucuk
            else:
                e = ttk.Entry(sol_panel, width=14)
                e.insert(0, deger)
                e.grid(row=i, column=1, sticky="e", padx=(6, 0), pady=2)
                self.giris[ad] = e

        satir = len(ALANLAR)
        ttk.Button(sol_panel, text="Tarama Alanı Seç", command=self.alan_sec).grid(
            row=satir, column=0, columnspan=2, sticky="ew", pady=(8, 2)
        )
        ttk.Button(sol_panel, text="Başlat / Durdur (F8)", command=self.degistir).grid(
            row=satir + 1, column=0, columnspan=2, sticky="ew", pady=2
        )

        self.lbl_alan = ttk.Label(sol_panel, text=self.alan_ozeti(), wraplength=240)
        self.lbl_alan.grid(row=satir + 2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        sag_panel = ttk.LabelFrame(ana, text="Hedef Resimleri (Çoklu Yönetim)", padding=8)
        sag_panel.pack(side="right", fill="both", expand=True)

        buton_satiri = ttk.Frame(sag_panel)
        buton_satiri.pack(fill="x", pady=(0, 6))
        ttk.Button(buton_satiri, text="Masaüstünden Ekle", command=self.dosyadan_ekle).pack(side="left", padx=(0, 4))
        ttk.Button(buton_satiri, text="Ekrandan Seç", command=self.ekrandan_hedef_sec).pack(side="left", padx=(0, 4))
        ttk.Button(buton_satiri, text="Aç / Kapat", command=self.secili_ac_kapat).pack(side="left", padx=(0, 4))
        ttk.Button(buton_satiri, text="Sil", command=self.secili_sil).pack(side="left", padx=(0, 4))
        ttk.Button(buton_satiri, text="Klasör", command=self.klasor_ac).pack(side="right")

        self.liste_tuval = tk.Canvas(sag_panel, highlightthickness=0)
        scrollbar = ttk.Scrollbar(sag_panel, orient="vertical", command=self.liste_tuval.yview)
        self.liste_icerik = ttk.Frame(self.liste_tuval)
        self.liste_icerik.bind(
            "<Configure>", lambda e: self.liste_tuval.configure(scrollregion=self.liste_tuval.bbox("all"))
        )
        self.liste_tuval.create_window((0, 0), window=self.liste_icerik, anchor="nw")
        self.liste_tuval.configure(yscrollcommand=scrollbar.set)
        self.liste_tuval.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.secili_dosya = None
        self.hedef_satirlari = {}

        alt = ttk.Frame(kok, padding=(8, 0, 8, 8))
        alt.pack(fill="x")
        self.etiket_durum = ttk.Label(alt, text=self.durum_metni)
        self.etiket_durum.pack(side="left")

        self.hedefleri_yenile()
        self.izle()

    def durum_yaz(self, metin: str):
        with self.kilit:
            self.durum_metni = metin

    def alan_ozeti(self) -> str:
        if not self.alan:
            return "Alan: Seçilmedi"
        a = self.alan
        return f"Alan: {a['width']}x{a['height']} ({a['left']}, {a['top']})"

    def hedef_dosyalari(self):
        uzantilar = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        return sorted(
            [p for p in HEDEFLER_KLASORU.iterdir() if p.is_file() and p.suffix.lower() in uzantilar],
            key=lambda p: p.name.lower(),
        )

    def hedefleri_yenile(self):
        for w in self.liste_icerik.winfo_children():
            w.destroy()
        self.onizleme_referanslari.clear()
        self.hedef_satirlari.clear()

        dosyalar = self.hedef_dosyalari()
        if not self.aktif_hedefler and dosyalar:
            self.aktif_hedefler = {d.name for d in dosyalar}

        for idx, yol in enumerate(dosyalar):
            aktif = yol.name in self.aktif_hedefler
            cerceve = ttk.Frame(self.liste_icerik, relief="groove", borderwidth=1, padding=4)
            cerceve.pack(fill="x", pady=3)

            img_bgr = bgr_oku(yol)
            if img_bgr is not None:
                rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
                pil_img = Image.fromarray(rgb)
                pil_img.thumbnail((64, 64))
                tk_img = ImageTk.PhotoImage(pil_img)
                self.onizleme_referanslari.append(tk_img)
                lbl_img = ttk.Label(cerceve, image=tk_img)
                lbl_img.pack(side="left", padx=(0, 8))

            bilgi = ttk.Frame(cerceve)
            bilgi.pack(side="left", fill="x", expand=True)
            durum_str = "AKTİF" if aktif else "PASİF"
            ttk.Label(bilgi, text=f"{yol.name}  [{durum_str}]").pack(anchor="w")
            if img_bgr is not None:
                h, w = img_bgr.shape[:2]
                ttk.Label(bilgi, text=f"Boyut: {w}x{h} px").pack(anchor="w")

            var_sec = tk.BooleanVar(value=(self.secili_dosya == yol.name))
            chk = ttk.Checkbutton(
                cerceve,
                text="Seç",
                variable=var_sec,
                command=lambda ad=yol.name: self.satir_sec(ad),
            )
            chk.pack(side="right")
            self.hedef_satirlari[yol.name] = (cerceve, var_sec)

            for widget in (cerceve, bilgi):
                widget.bind("<Button-1>", lambda _e, ad=yol.name: self.satir_sec(ad))

    def satir_sec(self, ad: str):
        self.secili_dosya = ad
        for isim, (_cerceve, var) in self.hedef_satirlari.items():
            var.set(isim == ad)

    def dosyadan_ekle(self):
        yollar = filedialog.askopenfilenames(
            title="Hedef resimlerini seç",
            initialdir=str(Path.home() / "Desktop"),
            filetypes=[("Resimler", "*.png *.jpg *.jpeg *.webp *.bmp"), ("Tüm dosyalar", "*.*")],
        )
        if not yollar:
            return
        for y in yollar:
            kaynak = Path(y)
            hedef = HEDEFLER_KLASORU / kaynak.name
            sayac = 1
            while hedef.exists():
                hedef = HEDEFLER_KLASORU / f"{kaynak.stem}_{sayac}{kaynak.suffix}"
                sayac += 1
            hedef.write_bytes(kaynak.read_bytes())
            self.aktif_hedefler.add(hedef.name)
            self.secili_dosya = hedef.name
        self.hedefleri_yenile()
        self.ayar_kaydet_sessiz()
        self.durum_yaz(f"{len(yollar)} resim eklendi")

    def secili_ac_kapat(self):
        if not self.secili_dosya:
            messagebox.showinfo("Bilgi", "Önce listeden bir hedef seç.")
            return
        if self.secili_dosya in self.aktif_hedefler:
            self.aktif_hedefler.remove(self.secili_dosya)
        else:
            self.aktif_hedefler.add(self.secili_dosya)
        self.hedefleri_yenile()
        self.ayar_kaydet_sessiz()

    def secili_sil(self):
        if not self.secili_dosya:
            messagebox.showinfo("Bilgi", "Önce listeden bir hedef seç.")
            return
        yol = HEDEFLER_KLASORU / self.secili_dosya
        if yol.exists():
            yol.unlink()
        self.aktif_hedefler.discard(self.secili_dosya)
        self.secili_dosya = None
        self.hedefleri_yenile()
        self.ayar_kaydet_sessiz()
        self.durum_yaz("Hedef silindi")

    def klasor_ac(self):
        os.startfile(str(HEDEFLER_KLASORU))

    def alan_sec(self):
        self.calisiyor = False
        self.kok.withdraw()
        self.kok.after(1200, lambda: self.secim_penceresi(False))

    def ekrandan_hedef_sec(self):
        self.calisiyor = False
        self.kok.withdraw()
        self.kok.after(1200, lambda: self.secim_penceresi(True))

    def secim_penceresi(self, hedef_mi: bool):
        with mss.mss() as s:
            m = s.monitors[1]
            ham = np.array(s.grab(m))[:, :, :3].copy()

        ust = tk.Toplevel(self.kok)
        ust.geometry(f"{m['width']}x{m['height']}+{m['left']}+{m['top']}")
        ust.overrideredirect(True)
        ust.attributes("-topmost", True)

        rgb = cv2.cvtColor(ham, cv2.COLOR_BGR2RGB)
        foto = ImageTk.PhotoImage(Image.fromarray(rgb))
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
            x1, x2 = sorted((bas[0], o.x))
            y1, y2 = sorted((bas[1], o.y))
            if x2 - x1 > 5 and y2 - y1 > 5:
                if hedef_mi:
                    kirp = ham[y1:y2, x1:x2]
                    ok, buf = cv2.imencode(".png", kirp)
                    if ok:
                        isim = f"hedef_{int(time.time() * 1000)}.png"
                        buf.tofile(str(HEDEFLER_KLASORU / isim))
                        self.aktif_hedefler.add(isim)
                        self.secili_dosya = isim
                        self.hedefleri_yenile()
                        self.durum_yaz(f"Eklendi: {isim}")
                else:
                    self.alan = {
                        "left": m["left"] + x1,
                        "top": m["top"] + y1,
                        "width": x2 - x1,
                        "height": y2 - y1,
                    }
                    self.lbl_alan.config(text=self.alan_ozeti())
                    self.durum_yaz("Tarama alanı seçildi")
                self.ayar_kaydet_sessiz()
            kapat()

        tuval.bind("<Button-1>", basildi)
        tuval.bind("<B1-Motion>", surukle)
        tuval.bind("<ButtonRelease-1>", birakildi)
        ust.bind("<Escape>", kapat)
        ust.focus_force()

    def ayarlari_oku(self):
        a = {ad: widget.get().strip().lower() for ad, widget in self.giris.items()}
        for ad in ("sol", "sag", "yukari", "asagi", "tik", "kos"):
            if a[ad] not in pydirectinput.KEYBOARD_MAPPING and not (ad == "tik" and a[ad] == "mouse"):
                raise ValueError(f"Geçersiz tuş: {a[ad]}")
        sayi = {
            "esik": float(a["esik"].replace(",", ".")),
            "uzak": float(a["uzak"].replace(",", ".")),
            "bekle": float(a["bekle"].replace(",", ".")),
            "max_basma": float(a["max_basma"].replace(",", ".")),
            "dongu_bekleme": float(a["dongu_bekleme"].replace(",", ".")),
        }
        if not (0.1 <= sayi["esik"] <= 0.99):
            raise ValueError("Benzerlik 0.10 - 0.99 olmalı")
        if a["olcek_modu"] not in OLCEK_TABLOSU:
            raise ValueError("Geçersiz ölçek modu")
        return a, sayi

    def ayar_kaydet_sessiz(self):
        try:
            a = {ad: widget.get().strip().lower() for ad, widget in self.giris.items()}
            veri = {
                **a,
                "alan": self.alan,
                "aktif_hedefler": sorted(self.aktif_hedefler),
            }
            AYAR_DOSYASI.write_text(json.dumps(veri, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def degistir(self):
        if self.calisiyor:
            self.calisiyor = False
            self.durum_yaz("Durduruldu")
            return
        try:
            a, sayi = self.ayarları_oku_guvenli()
            if not self.alan:
                raise ValueError("Önce tarama alanı seç")
            aktif_yollar = [HEDEFLER_KLASORU / ad for ad in sorted(self.aktif_hedefler) if (HEDEFLER_KLASORU / ad).exists()]
            if not aktif_yollar:
                raise ValueError("En az 1 aktif hedef resim ekle")
        except ValueError as hata:
            self.durum_yaz(str(hata))
            return

        self.ayar_kaydet_sessiz()
        self.calisiyor = True
        threading.Thread(
            target=self.dongu,
            args=(a, sayi, dict(self.alan), aktif_yollar),
            daemon=True,
        ).start()

    def ayarları_oku_guvenli(self):
        return self.ayarlari_oku()

    def dongu(self, a, sayi, alan, aktif_yollar):
        self.durum_yaz("1.5 sn içinde oyuna geç")
        time.sleep(1.5)

        olcekler = OLCEK_TABLOSU[a["olcek_modu"]]
        sablon_havuzu = []
        for yol in aktif_yollar:
            gri = gri_oku(yol)
            if gri is None:
                continue
            for o in olcekler:
                if o == 1.0:
                    resized = gri
                else:
                    resized = cv2.resize(gri, None, fx=o, fy=o, interpolation=cv2.INTER_AREA if o < 1.0 else cv2.INTER_LINEAR)
                if resized.shape[0] >= 8 and resized.shape[1] >= 8:
                    sablon_havuzu.append((yol.name, resized))

        if not sablon_havuzu:
            self.calisiyor = False
            self.durum_yaz("Hata: Geçerli şablon yok")
            return

        son_tuslar = []
        kayip_sayaci = 0

        try:
            with mss.mss() as s:
                m = s.monitors[1]
                mx = m["left"] + m["width"] // 2
                my = m["top"] + m["height"] // 2

                while self.calisiyor:
                    ham = np.array(s.grab(alan))
                    gri_ekran = cv2.cvtColor(ham, cv2.COLOR_BGRA2GRAY)
                    eh, ew = gri_ekran.shape[:2]

                    en_iyi = None
                    for isim, sablon in sablon_havuzu:
                        sh, sw = sablon.shape[:2]
                        if sh > eh or sw > ew:
                            continue
                        sonuc = cv2.matchTemplate(gri_ekran, sablon, cv2.TM_CCOEFF_NORMED)
                        _, puan, _, yer = cv2.minMaxLoc(sonuc)
                        if puan >= sayi["esik"] and (en_iyi is None or puan > en_iyi[0]):
                            cx = alan["left"] + yer[0] + sw // 2
                            cy = alan["top"] + yer[1] + sh // 2
                            en_iyi = (puan, cx, cy, sw, sh, isim)

                    if en_iyi is None:
                        kayip_sayaci += 1
                        if kayip_sayaci <= 2 and son_tuslar:
                            # Kısa kopmalarda yönü aniden kesme
                            try:
                                for t in son_tuslar:
                                    pydirectinput.keyDown(t)
                                time.sleep(0.03)
                            finally:
                                for t in son_tuslar:
                                    pydirectinput.keyUp(t)
                        self.durum_yaz("Hedef aranıyor")
                        time.sleep(0.03)
                        continue

                    kayip_sayaci = 0
                    puan, x, y, w, h, isim = en_iyi
                    dx = x - mx
                    dy = y - my

                    tuslar = []
                    if abs(dx) > w * 0.35:
                        tuslar.append(a["sag"] if dx > 0 else a["sol"])
                    if abs(dy) > h * 0.35:
                        tuslar.append(a["asagi"] if dy > 0 else a["yukari"])

                    if not tuslar:
                        son_tuslar = []
                        self.durum_yaz(f"Tıklandı ({isim} {puan:.2f})")
                        if a["tik"] == "mouse":
                            pydirectinput.mouseDown()
                            time.sleep(0.04)
                            pydirectinput.mouseUp()
                        else:
                            pydirectinput.keyDown(a["tik"])
                            time.sleep(0.04)
                            pydirectinput.keyUp(a["tik"])
                        time.sleep(sayi["bekle"])
                        continue

                    uzaklik = max(abs(dx), abs(dy))
                    hareket_tuslari = list(tuslar)
                    if uzaklik > sayi["uzak"]:
                        hareket_tuslari.insert(0, a["kos"])

                    son_tuslar = list(tuslar)
                    basma_suresi = min(sayi["max_basma"], max(0.025, uzaklik / 1100.0))
                    self.durum_yaz(f"{isim} ({puan:.2f}) -> {int(uzaklik)}px")

                    try:
                        for t in hareket_tuslari:
                            pydirectinput.keyDown(t)
                        time.sleep(basma_suresi)
                    finally:
                        for t in reversed(hareket_tuslari):
                            pydirectinput.keyUp(t)

                    if sayi["dongu_bekleme"] > 0:
                        time.sleep(sayi["dongu_bekleme"])
        except Exception as hata:
            self.calisiyor = False
            self.durum_yaz(f"Hata: {hata}")
        finally:
            for t in (a["sol"], a["sag"], a["yukari"], a["asagi"], a["kos"]):
                try:
                    pydirectinput.keyUp(t)
                except Exception:
                    pass

    def izle(self):
        basili = bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)
        if basili and not self.f8_onceki:
            self.degistir()
        self.f8_onceki = basili

        with self.kilit:
            metin = self.durum_metni
        self.etiket_durum.config(text=metin)
        self.kok.after(35, self.izle)


if __name__ == "__main__":
    kok = tk.Tk()
    Uygulama(kok)
    kok.mainloop()
