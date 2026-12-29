"""Offline oyun için maden yardımcısı (Windows). F8: Başlat/Durdur."""
import ctypes, json, threading, time, tkinter as tk
from pathlib import Path

import cv2
import mss
import numpy as np
import pydirectinput
from PIL import Image, ImageTk

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # ekran ölçekleme hatasını önler
except Exception:
    pass
pydirectinput.PAUSE = 0

KLASOR = Path(__file__).parent
AYAR, SEKIL = KLASOR / "ayarlar.json", KLASOR / "sekil.png"
ALANLAR = [("sol", "Sola bak", "left"), ("sag", "Sağa bak", "right"),
           ("yukari", "Yukarı bak", "up"), ("asagi", "Aşağı bak", "down"),
           ("tik", "Tıklama (mouse veya tuş)", "mouse"), ("kos", "Hızlandırma", "shift"),
           ("esik", "Benzerlik (0.50-0.95)", "0.70"), ("uzak", "Shift mesafesi (piksel)", "200"),
           ("bekle", "Tık sonrası bekleme (sn)", "0.4")]


def ekran(bolge=None):
    with mss.mss() as s:
        return np.array(s.grab(bolge or s.monitors[1]))[:, :, :3].copy()


class Uygulama:
    def __init__(self, kok):
        self.kok, self.calisiyor, self.f8, self.durum_metni = kok, False, False, "Hazır"
        kok.title("Maden Yardımcısı")
        kok.attributes("-topmost", True)
        kayit = json.loads(AYAR.read_text()) if AYAR.exists() else {}
        self.alan = kayit.get("alan")
        self.giris = {}
        for i, (ad, etiket, varsayilan) in enumerate(ALANLAR):
            tk.Label(kok, text=etiket).grid(row=i, column=0, sticky="w", padx=6)
            e = tk.Entry(kok, width=10)
            e.insert(0, kayit.get(ad, varsayilan))
            e.grid(row=i, column=1, padx=6, pady=2)
            self.giris[ad] = e
        n = len(ALANLAR)
        tk.Button(kok, text="Tarama alanı seç", command=lambda: self.sec(False)).grid(row=n, column=0, sticky="ew")
        tk.Button(kok, text="Şekil seç", command=lambda: self.sec(True)).grid(row=n, column=1, sticky="ew")
        tk.Button(kok, text="Başlat / Durdur (F8)", command=self.degistir).grid(row=n + 1, columnspan=2, sticky="ew")
        self.etiket = tk.Label(kok)
        self.etiket.grid(row=n + 2, columnspan=2)
        self.izle()

    def sec(self, sekil_mi):
        self.calisiyor = False
        self.kok.withdraw()
        self.kok.after(2000, lambda: self.secim_penceresi(sekil_mi))  # oyuna geçmek için süre

    def secim_penceresi(self, sekil_mi):
        resim = ekran()
        ust = tk.Toplevel(self.kok)
        ust.attributes("-fullscreen", True)
        ust.attributes("-topmost", True)
        foto = ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(resim, cv2.COLOR_BGR2RGB)))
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
            tuval.create_rectangle(o.x, o.y, o.x, o.y, outline="red", width=2, tags="k")

        def birakildi(o):
            x1, x2 = sorted((bas[0], o.x))
            y1, y2 = sorted((bas[1], o.y))
            if x2 - x1 > 5 and y2 - y1 > 5:
                if sekil_mi:
                    cv2.imencode(".png", resim[y1:y2, x1:x2])[1].tofile(str(SEKIL))
                else:
                    self.alan = {"left": x1, "top": y1, "width": x2 - x1, "height": y2 - y1}
                self.durum_metni = "Seçildi"
            kapat()

        tuval.bind("<Button-1>", basildi)
        tuval.bind("<B1-Motion>", lambda o: tuval.coords("k", bas[0], bas[1], o.x, o.y))
        tuval.bind("<ButtonRelease-1>", birakildi)
        ust.bind("<Escape>", kapat)
        ust.focus_force()

    def degistir(self):
        if self.calisiyor:
            self.calisiyor, self.durum_metni = False, "Durduruldu"
            return
        a = {ad: e.get().strip().lower() for ad, e in self.giris.items()}
        try:
            for ad in ("sol", "sag", "yukari", "asagi", "tik", "kos"):
                if a[ad] not in pydirectinput.KEYBOARD_MAPPING and not (ad == "tik" and a[ad] == "mouse"):
                    raise ValueError(f"Geçersiz tuş: {a[ad]}")
            sayi = {k: float(a[k].replace(",", ".")) for k in ("esik", "uzak", "bekle")}
            if not self.alan or not SEKIL.exists():
                raise ValueError("Önce alan ve şekil seç")
        except ValueError as hata:
            self.durum_metni = str(hata)
            return
        AYAR.write_text(json.dumps({**a, "alan": self.alan}))
        self.calisiyor = True
        threading.Thread(target=self.dongu, args=(a, sayi, dict(self.alan)), daemon=True).start()

    def bul(self, sablonlar, alan, esik):
        goruntu = ekran(alan)
        en_iyi = None
        for s in sablonlar:
            h, w = s.shape[:2]
            if h > goruntu.shape[0] or w > goruntu.shape[1]:
                continue
            _, puan, _, yer = cv2.minMaxLoc(cv2.matchTemplate(goruntu, s, cv2.TM_CCOEFF_NORMED))
            if puan >= esik and (not en_iyi or puan > en_iyi[0]):
                en_iyi = (puan, alan["left"] + yer[0] + w // 2, alan["top"] + yer[1] + h // 2, w, h)
        return en_iyi

    def dongu(self, a, sayi, alan):
        self.durum_metni = "3 sn içinde oyuna geç"
        time.sleep(3)
        sablon = cv2.imdecode(np.fromfile(str(SEKIL), np.uint8), cv2.IMREAD_COLOR)
        sablonlar = [cv2.resize(sablon, None, fx=o, fy=o) for o in ((1.0,) if sayi["esik"] >= 0.9 else (1.0, 0.85, 1.15, 0.7, 1.3))]
        with mss.mss() as s:
            m = s.monitors[1]
        mx, my = m["width"] // 2, m["height"] // 2  # crosshair: ekranın ortası
        try:
            while self.calisiyor:
                hedef = self.bul(sablonlar, alan, sayi["esik"])
                if not hedef:
                    self.durum_metni = "Hedef aranıyor"
                    time.sleep(0.1)
                    continue
                _, x, y, w, h = hedef
                dx, dy = x - mx, y - my
                tuslar = []
                if abs(dx) > w * 0.35:  # kenara yakın olması yeterli
                    tuslar.append(a["sag"] if dx > 0 else a["sol"])
                if abs(dy) > h * 0.35:
                    tuslar.append(a["asagi"] if dy > 0 else a["yukari"])
                if not tuslar:
                    self.durum_metni = "Tıklandı"
                    if a["tik"] == "mouse":
                        pydirectinput.mouseDown()
                        time.sleep(0.05)
                        pydirectinput.mouseUp()
                    else:
                        pydirectinput.keyDown(a["tik"])
                        time.sleep(0.05)
                        pydirectinput.keyUp(a["tik"])
                    time.sleep(sayi["bekle"])
                    continue
                uzaklik = max(abs(dx), abs(dy))
                if uzaklik > sayi["uzak"]:
                    tuslar.insert(0, a["kos"])
                self.durum_metni = f"Hedefe gidiliyor ({int(uzaklik)} px)"
                try:
                    for t in tuslar:
                        pydirectinput.keyDown(t)
                    time.sleep(min(0.12, max(0.01, uzaklik / 3000)))  # yakında kısa dokunuş
                finally:
                    for t in tuslar:
                        pydirectinput.keyUp(t)
                time.sleep(0.05)
        except Exception as hata:
            self.calisiyor, self.durum_metni = False, f"Hata: {hata}"

    def izle(self):
        basili = bool(ctypes.windll.user32.GetAsyncKeyState(0x77) & 0x8000)  # F8
        if basili and not self.f8:
            self.degistir()
        self.f8 = basili
        self.etiket.config(text=self.durum_metni)
        self.kok.after(50, self.izle)


if __name__ == "__main__":
    kok = tk.Tk()
    Uygulama(kok)
    kok.mainloop()
