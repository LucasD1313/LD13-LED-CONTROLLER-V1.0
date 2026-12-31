"""LD13 LED CONTROLLER - Windows Bluetooth RGB controller."""
from __future__ import annotations
import asyncio
import base64
import colorsys
import json
import math
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

MAC = os.environ.get("LD13_LED_MAC", "").strip()
UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
ON = bytes.fromhex("7E FF 04 01 FF FF FF FF EF")
NAME = "LD13 LED CONTROLLER"
DEVICE = "LEDBLE • Bluetooth RGB"
SETTINGS = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "LD13 LED Controller" / "settings.json"
BG, PANEL, LINE = "#111318", "#1b1e26", "#303441"
FG, MUTED, ACCENT = "#f4f5f8", "#9da6b8", "#8b69ff"
DEFAULTS = ["#ff3030", "#ff9b30", "#f4ed42", "#28e786", "#328aff", "#a56bff", "#ffffff"]

# Restart only the adapter used by the original Windows test.
# The app itself remains unprivileged; Windows asks for UAC consent.
BLUETOOTH_RESET_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
try {
    $adapters = @(Get-PnpDevice -Class Bluetooth -PresentOnly |
        Where-Object { $_.FriendlyName -eq 'Generic Bluetooth Radio' })
    if ($adapters.Count -ne 1) { exit 2 }
    $id = $adapters[0].InstanceId
    try {
        Disable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction Stop
        Start-Sleep -Seconds 5
    }
    finally {
        Enable-PnpDevice -InstanceId $id -Confirm:$false -ErrorAction Stop
    }
    Start-Sleep -Seconds 3
    exit 0
}
catch {
    exit 1
}
"""

def reset_bluetooth():
    """Run one elevated reset at launch, not on each BLE retry."""
    if sys.platform != "win32" or os.environ.get("LD13_SKIP_BT_RESET") == "1":
        return "Ignorado", "Reinício automático desativado."
    powershell = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) /
                     "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")
    payload = base64.b64encode(BLUETOOTH_RESET_SCRIPT.encode("utf-16-le")).decode("ascii")
    # Fixed script, no interpolated user input. The elevated process restores
    # the same InstanceId in a finally block, including on a disable error.
    launcher = (
        "$ErrorActionPreference = 'Stop'; "
        "try { $p = Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') "
        "-ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand','"
        + payload + "') -Verb RunAs -WindowStyle Hidden -Wait -PassThru; "
        "exit $p.ExitCode } catch { exit 3 }"
    )
    encoded = base64.b64encode(launcher.encode("utf-16-le")).decode("ascii")
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            check=False,
        )
    except OSError:
        return "Aviso", "Não foi possível iniciar o PowerShell. Tentando conectar normalmente."
    if result.returncode == 0:
        return "Reiniciado", "Adaptador reiniciado. Procurando a fita..."
    if result.returncode == 2:
        return "Aviso", "Adaptador Generic Bluetooth Radio ausente ou duplicado. Sem reinício."
    if result.returncode == 3:
        return "Aviso", "Elevação não concedida ou indisponível. Tentando conectar normalmente."
    return "Aviso", "Falha no reinício. Verifique se o adaptador Bluetooth está habilitado."

def rgb_packet(rgb):
    return bytes([0x7E,0xFF,0x05,0x03,*[max(0,min(255,round(x))) for x in rgb],0xFF,0xEF])

def hex_rgb(s):
    if not isinstance(s,str) or len(s)!=7 or not s.startswith("#"):
        raise ValueError("Use #RRGGBB")
    return tuple(int(s[i:i+2],16) for i in (1,3,5))

def as_hex(rgb):
    return "#"+"".join(f"{max(0,min(255,round(i))):02x}" for i in rgb)

def output_rgb(color, brightness, power, effect="Fixa", phase=0):
    if not power:
        return (0,0,0)
    level = max(0,min(100,brightness))/100
    rgb = hex_rgb(color)
    if effect == "Arco-íris":
        rgb = tuple(x*255 for x in colorsys.hsv_to_rgb(phase%1,1,1))
    elif effect == "Respiração":
        level *= .08+.92*(1+math.sin(phase*math.tau))/2
    return tuple(round(x*level) for x in rgb)

def load_settings():
    result = dict(color="#a56bff", brightness=100, power=True, favorites=DEFAULTS.copy(), speed=35)
    try:
        data=json.loads(SETTINGS.read_text(encoding="utf-8"))
        hex_rgb(data.get("color",result["color"]))
        result["color"]=data.get("color",result["color"])
        result["brightness"]=max(0,min(100,int(data.get("brightness",100))))
        result["power"]=bool(data.get("power",True))
        result["speed"]=max(1,min(100,int(data.get("speed",35))))
        fav=data.get("favorites",DEFAULTS)
        if isinstance(fav,list):
            result["favorites"]=[as_hex(hex_rgb(x)) for x in fav[:7]] or DEFAULTS.copy()
    except (ValueError, OSError, TypeError, AttributeError):
        pass
    return result

class BluetoothWorker:
    """All BLE operations run on a dedicated event loop."""
    def __init__(self, events):
        self.events=events
        self.lock=threading.Lock()
        self.desired=((0,0,0),False)
        self.stop=threading.Event()
        self.enabled=True
        self.generation=0
        self.thread=threading.Thread(target=self.run,daemon=True)

    def set_rgb(self,rgb,power):
        with self.lock:
            self.desired=(rgb,power)

    def reconnect(self):
        with self.lock:
            self.enabled=True
            self.generation+=1

    def disconnect(self):
        with self.lock:
            self.enabled=False
            self.generation+=1

    def snapshot(self):
        with self.lock:
            return self.enabled,self.generation,self.desired

    def post(self,status,detail=""):
        self.events.put(("ble",status,detail))

    def run(self):
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError:
            self.post("Erro","Instale a biblioteca Bleak usando INICIAR.bat.")
            return
        if sys.platform == "win32" and os.environ.get("LD13_SKIP_BT_RESET") != "1":
            self.post("Reiniciando Bluetooth", "Autorize o PowerShell como administrador no aviso do Windows.")
            status, detail = reset_bluetooth()
            self.post(status, detail)
            if status == "Aviso":
                self.stop.wait(2)
        if not self.stop.is_set():
            asyncio.run(self.loop(BleakClient, BleakScanner))

    async def loop(self,client_type,scanner=None):
        retry=1
        while not self.stop.is_set():
            enabled, gen, _=self.snapshot()
            if not enabled:
                await asyncio.sleep(.15)
                continue
            self.post("Conectando","Procurando a controladora Bluetooth...")
            try:
                target=MAC
                if scanner is not None:
                    if MAC:
                        target=await scanner.find_device_by_address(MAC,timeout=12)
                    else:
                        devices=await scanner.discover(timeout=8)
                        matches=[d for d in devices if (d.name or "").upper().startswith("LEDBLE")]
                        if len(matches)>1:
                            raise RuntimeError("Varias fitas LEDBLE: configure LD13_LED_MAC.")
                        target=matches[0] if matches else None
                    if target is None:
                        raise RuntimeError("Fita LEDBLE nao encontrada.")
                if self.stop.is_set() or self.snapshot()[:2]!=(True,gen):
                    continue
                async with client_type(target,timeout=12) as client:
                    if not client.is_connected:
                        raise RuntimeError("Conexão não estabelecida.")
                    retry=1
                    self.post("Conectado","Bluetooth LE • RGB disponível")
                    last=None
                    while not self.stop.is_set():
                        active,new_gen,(rgb,power)=self.snapshot()
                        if not active or gen!=new_gen:
                            break
                        if not client.is_connected:
                            raise RuntimeError("A controladora foi desconectada.")
                        if (rgb,power)!=last:
                            if power and (last is None or not last[1]):
                                await client.write_gatt_char(UUID,ON,response=True)
                                await asyncio.sleep(.08)
                            await client.write_gatt_char(UUID,rgb_packet(rgb),response=True)
                            last=(rgb,power)
                        await asyncio.sleep(.10)
            except Exception as exc:
                if not self.stop.is_set():
                    self.post("Reconectando",str(exc).replace("\n"," ")[:140])
                    for _ in range(retry*10):
                        if self.stop.is_set() or self.snapshot()[:2]!=(True,gen):
                            break
                        await asyncio.sleep(.1)
                    retry=min(8,retry*2)
            if not self.snapshot()[0]:
                self.post("Desconectado","Clique em Conectar para retomar o controle.")
        self.post("Desconectado")

class App:
    def __init__(self, root):
        self.root=root
        root.title(NAME)
        root.configure(bg=BG)
        root.geometry("870x645")
        root.minsize(820,620)
        root.protocol("WM_DELETE_WINDOW",self.close)
        self.settings=load_settings()
        self.color=self.settings["color"]
        self.brightness=tk.IntVar(value=self.settings["brightness"])
        self.power=self.settings["power"]
        self.speed=tk.IntVar(value=self.settings["speed"])
        self.effect=tk.StringVar(value="Fixa")
        self.favorites=self.settings["favorites"]
        self.events=queue.Queue()
        self.worker=BluetoothWorker(self.events)
        self.status="Conectando"
        self.phase=0.0
        self.last_tick=time.monotonic()
        self.saved=None
        self.save_job=None
        self.exiting=False
        self.tray=None
        self.h,self.s,self.v=colorsys.rgb_to_hsv(*(x/255 for x in hex_rgb(self.color)))
        self.build()
        self.refresh_color()
        self.tick()
        self.worker.thread.start()
        root.after(100,self.drain)
        self.init_tray()

    def label(self,parent,text="",size=11,color=FG,bold=False,**kw):
        return tk.Label(parent,text=text,font=("Segoe UI",size,"bold" if bold else "normal"),fg=color,bg=parent.cget("bg"),**kw)

    def button(self,parent,text,cmd,bg=LINE,fg=FG,**kw):
        return tk.Button(parent,text=text,command=cmd,bg=bg,fg=fg,activebackground=ACCENT,activeforeground="white",relief="flat",borderwidth=0,cursor="hand2",font=("Segoe UI",10,"bold"),padx=13,pady=7,**kw)

    def section(self,parent,title):
        panel=tk.Frame(parent,bg=PANEL,padx=18,pady=15)
        self.label(panel,title,13,bold=True).pack(anchor="w",pady=(0,8))
        return panel

    def build(self):
        header=tk.Frame(self.root,bg=BG,padx=24,pady=13)
        header.pack(fill="x")
        brand=tk.Frame(header,bg=BG)
        brand.pack(side="left")
        self.label(brand,"LD13",23,ACCENT,True).pack(side="left")
        self.label(brand," LED CONTROLLER",17,FG,True).pack(side="left")
        self.status_label=self.label(header,"●  Conectando",11,MUTED,True)
        self.status_label.pack(side="right")
        device=tk.Frame(self.root,bg=PANEL,padx=16,pady=10)
        device.pack(fill="x",padx=24,pady=(0,12))
        left=tk.Frame(device,bg=PANEL)
        left.pack(side="left",fill="x",expand=True)
        self.label(left,DEVICE,12,FG,True).pack(anchor="w")
        self.detail=self.label(left,MAC or "Busca automática de LEDBLE",9,MUTED,anchor="w",wraplength=520,justify="left")
        self.detail.pack(anchor="w")
        self.disconnect_btn=self.button(device,"Desconectar",self.toggle_connection)
        self.disconnect_btn.pack(side="right",padx=(8,0))
        self.button(device,"Reconectar",self.worker.reconnect).pack(side="right")
        body=tk.Frame(self.root,bg=BG)
        body.pack(fill="both",expand=True,padx=24)
        body.grid_columnconfigure(0,weight=3)
        body.grid_columnconfigure(1,weight=2)
        body.grid_rowconfigure(0,weight=1)
        palette=self.section(body,"Cor da iluminação")
        palette.grid(row=0,column=0,sticky="nsew",padx=(0,12))
        self.sv=tk.Canvas(palette,width=350,height=166,bg=PANEL,highlightthickness=0,cursor="crosshair")
        self.sv.pack(fill="x",expand=False)
        self.sv.bind("<Configure>",lambda e:self.draw_sv())
        self.sv.bind("<Button-1>",self.pick_sv)
        self.sv.bind("<B1-Motion>",self.pick_sv)
        self.hue=tk.Canvas(palette,height=19,bg=PANEL,highlightthickness=0,cursor="hand2")
        self.hue.pack(fill="x",pady=(10,10))
        self.hue.bind("<Configure>",lambda e:self.draw_hue())
        self.hue.bind("<Button-1>",self.pick_hue)
        self.hue.bind("<B1-Motion>",self.pick_hue)
        colorrow=tk.Frame(palette,bg=PANEL)
        colorrow.pack(fill="x")
        self.swatch=tk.Frame(colorrow,width=36,height=32,bg=self.color)
        self.swatch.pack(side="left",padx=(0,8))
        self.swatch.pack_propagate(False)
        self.hex_var=tk.StringVar(value=self.color.upper())
        self.hex_entry=tk.Entry(colorrow,textvariable=self.hex_var,bg=BG,fg=FG,insertbackground=FG,font=("Consolas",12),relief="flat",width=10)
        self.hex_entry.pack(side="left",ipady=6)
        self.hex_entry.bind("<Return>",lambda e:self.apply_hex())
        self.button(colorrow,"Aplicar",self.apply_hex).pack(side="left",padx=7)
        self.button(colorrow,"+",self.add_favorite,bg=ACCENT,fg="#ffffff").pack(side="right")
        self.label(palette,"Favoritas  •  + para salvar a cor atual",10,MUTED).pack(anchor="w",pady=(14,6))
        self.fav_row=tk.Frame(palette,bg=PANEL)
        self.fav_row.pack(fill="x")
        self.draw_favorites()
        right=self.section(body,"Iluminação")
        right.grid(row=0,column=1,sticky="nsew")
        self.preview=tk.Canvas(right,height=78,bg=BG,highlightthickness=0)
        self.preview.pack(fill="x")
        self.power_btn=self.button(right,"LIGADA",self.toggle_power,bg=ACCENT)
        self.power_btn.pack(fill="x",pady=(12,10))
        self.bright_label=self.label(right,"Brilho",11,MUTED)
        self.bright_label.pack(anchor="w")
        self.scale(right,self.brightness,0,100,self.change_brightness)
        self.label(right,"Modo",11,MUTED).pack(anchor="w",pady=(10,4))
        modes=tk.Frame(right,bg=PANEL)
        modes.pack(fill="x")
        self.mode_buttons=[]
        for title in ("Fixa","Arco-íris","Respiração"):
            b=tk.Button(modes,text=title,command=lambda name=title:self.select_mode(name),bg=LINE,fg=FG,activebackground=ACCENT,activeforeground=FG,relief="flat",font=("Segoe UI",9,"bold"),pady=7,cursor="hand2")
            b.pack(side="left",fill="x",expand=True,padx=(0,3))
            self.mode_buttons.append((title,b))
        self.speed_label=self.label(right,"Velocidade",10,MUTED)
        self.speed_label.pack(anchor="w",pady=(12,0))
        self.scale(right,self.speed,1,100,lambda _:self.schedule_save())
        self.select_mode("Fixa")
        foot=tk.Frame(self.root,bg=BG,padx=24,pady=12)
        foot.pack(fill="x")
        self.label(foot,"v1.0 • Controle Bluetooth direto",9,MUTED).pack(side="left")
        self.tray_button=self.button(foot,"Minimizar na bandeja",self.hide)
        self.tray_button.pack(side="right")

    def scale(self,parent,var,minimum,maximum,callback):
        s=tk.Scale(parent,variable=var,from_=minimum,to=maximum,orient="horizontal",command=callback,showvalue=False,bg=PANEL,fg=FG,troughcolor=LINE,activebackground=ACCENT,highlightthickness=0,bd=0,sliderrelief="flat",sliderlength=18)
        s.pack(fill="x")

    def draw_sv(self):
        w,h=self.sv.winfo_width(),self.sv.winfo_height()
        if w<2 or h<2:return
        # A PPM bitmap avoids thousands of canvas objects.
        pixels=bytearray()
        rr,gg,bb=colorsys.hsv_to_rgb(self.h,1,1)
        for y in range(h):
            v=1-y/max(1,h-1)
            row=bytearray()
            for x in range(w):
                s=x/max(1,w-1)
                row.extend((round(255*v*(1-s+s*rr)),round(255*v*(1-s+s*gg)),round(255*v*(1-s+s*bb))))
            pixels.extend(row)
        self.sv_img=tk.PhotoImage(data=f"P6\n{w} {h}\n255\n".encode()+pixels,format="PPM")
        self.sv.delete("all")
        self.sv.create_image(0,0,anchor="nw",image=self.sv_img)
        self.draw_sv_cursor()

    def draw_sv_cursor(self):
        self.sv.delete("cursor")
        x=self.s*(self.sv.winfo_width()-1)
        y=(1-self.v)*(self.sv.winfo_height()-1)
        self.sv.create_oval(x-6,y-6,x+6,y+6,outline="black",width=4,tags="cursor")
        self.sv.create_oval(x-6,y-6,x+6,y+6,outline="white",width=2,tags="cursor")

    def draw_hue(self):
        w,h=self.hue.winfo_width(),self.hue.winfo_height()
        if w<2 or h<2:return
        self.hue.delete("all")
        for x in range(0,w,2):
            c=as_hex(tuple(v*255 for v in colorsys.hsv_to_rgb(x/max(1,w-1),1,1)))
            self.hue.create_rectangle(x,0,x+2,h,fill=c,outline="")
        x=self.h*(w-1)
        self.hue.create_rectangle(x-3,1,x+3,h-1,outline="white",width=2)

    def pick_sv(self,e):
        self.s=max(0,min(1,e.x/max(1,self.sv.winfo_width()-1)))
        self.v=1-max(0,min(1,e.y/max(1,self.sv.winfo_height()-1)))
        self.set_from_hsv()

    def pick_hue(self,e):
        self.h=max(0,min(.99999,e.x/max(1,self.hue.winfo_width()-1)))
        self.draw_sv()
        self.draw_hue()
        self.set_from_hsv()

    def set_from_hsv(self):
        self.color=as_hex(tuple(x*255 for x in colorsys.hsv_to_rgb(self.h,self.s,self.v)))
        self.select_mode("Fixa")
        self.refresh_color()
        self.schedule_save()

    def set_color(self,color):
        self.color=as_hex(hex_rgb(color))
        self.h,self.s,self.v=colorsys.rgb_to_hsv(*(v/255 for v in hex_rgb(self.color)))
        self.draw_sv()
        self.draw_hue()
        self.select_mode("Fixa")
        self.refresh_color()
        self.schedule_save()

    def apply_hex(self):
        try:self.set_color(self.hex_var.get().strip())
        except ValueError:messagebox.showerror(NAME,"Digite uma cor no formato #RRGGBB.")

    def refresh_color(self):
        self.hex_var.set(self.color.upper())
        self.swatch.configure(bg=self.color)
        self.draw_sv_cursor()
        self.bright_label.configure(text=f"Brilho  •  {self.brightness.get()}%")
        self.power_btn.configure(text="●  LIGADA" if self.power else "○  DESLIGADA",bg=ACCENT if self.power else LINE)

    def draw_favorites(self):
        for child in self.fav_row.winfo_children():child.destroy()
        for c in self.favorites:
            b=tk.Button(self.fav_row,bg=c,activebackground=c,relief="flat",borderwidth=0,height=2,command=lambda color=c:self.set_color(color),cursor="hand2")
            b.pack(side="left",fill="x",expand=True,padx=(0,5))
            b.bind("<Button-3>",lambda e,color=c:self.remove_favorite(color))

    def add_favorite(self):
        if self.color in self.favorites:return
        self.favorites=[self.color]+self.favorites[:6]
        self.draw_favorites()
        self.schedule_save()

    def remove_favorite(self,color):
        self.favorites.remove(color)
        self.draw_favorites()
        self.schedule_save()

    def select_mode(self,mode):
        self.effect.set(mode)
        self.phase=0
        for name,b in self.mode_buttons:b.configure(bg=ACCENT if name==mode else LINE)

    def change_brightness(self,_):
        self.bright_label.configure(text=f"Brilho  •  {self.brightness.get()}%")
        self.schedule_save()

    def toggle_power(self):
        self.power=not self.power
        self.refresh_color()
        self.schedule_save()

    def toggle_connection(self):
        if self.worker.snapshot()[0]:
            self.worker.disconnect()
            self.status="Desconectando"
            self.disconnect_btn.configure(text="Conectar")
        else:
            self.worker.reconnect()
            self.disconnect_btn.configure(text="Desconectar")

    def schedule_save(self):
        if self.save_job:self.root.after_cancel(self.save_job)
        self.save_job=self.root.after(350,self.save)

    def save(self):
        self.save_job=None
        data=dict(color=self.color,brightness=self.brightness.get(),power=self.power,favorites=self.favorites,speed=self.speed.get())
        try:
            SETTINGS.parent.mkdir(parents=True,exist_ok=True)
            tmp=SETTINGS.with_suffix(".tmp")
            tmp.write_text(json.dumps(data,indent=2),encoding="utf-8")
            tmp.replace(SETTINGS)
        except OSError:pass

    def tick(self):
        if self.exiting:return
        now=time.monotonic()
        self.phase=(self.phase+(now-self.last_tick)*(.08+self.speed.get()/100*.8))%1
        self.last_tick=now
        rgb=output_rgb(self.color,self.brightness.get(),self.power,self.effect.get(),self.phase)
        self.worker.set_rgb(rgb,self.power)
        c=as_hex(rgb)
        w,h=self.preview.winfo_width(),self.preview.winfo_height()
        self.preview.delete("all")
        self.preview.create_rectangle(0,0,w,h,fill=BG,outline="")
        self.preview.create_rectangle(10,h/2-10,w-10,h/2+10,fill="#282b33",outline="")
        for i in range(16):
            x=18+i*max(1,w-36)/15
            self.preview.create_oval(x-5,h/2-5,x+5,h/2+5,fill=c if any(rgb) else "#393d47",outline="")
        self.root.after(100,self.tick)

    def drain(self):
        if self.exiting:return
        try:
            while True:
                e=self.events.get_nowait()
                if e[0]=="ble":
                    _,self.status,detail=e
                    color="#41dd94" if self.status=="Conectado" else "#ffb75d" if self.status in ("Conectando","Reconectando","Reiniciando Bluetooth","Aviso") else MUTED
                    self.status_label.configure(text="●  "+self.status,fg=color)
                    self.detail.configure(text=detail or MAC or "Busca automática de LEDBLE")
                    self.disconnect_btn.configure(text="Desconectar" if self.worker.snapshot()[0] else "Conectar")
                elif e[0]=="show":
                    self.root.deiconify()
                    self.root.lift()
                elif e[0]=="exit":
                    self.close()
        except queue.Empty:pass
        if not self.exiting:self.root.after(100,self.drain)

    def init_tray(self):
        try:
            import pystray
            from PIL import Image, ImageDraw
            img=Image.new("RGBA",(64,64),(17,19,24,255))
            d=ImageDraw.Draw(img)
            d.rounded_rectangle((7,7,57,57),radius=13,fill=(139,105,255))
            d.line((20,20,20,44,31,44),fill="white",width=5)
            d.line((36,20,44,20,50,26,50,38,44,44,36,44,36,20),fill="white",width=4)
            self.tray=pystray.Icon("LD13",img,NAME,menu=pystray.Menu(pystray.MenuItem("Abrir",lambda *_:self.events.put(("show",)),default=True),pystray.MenuItem("Sair",lambda *_:self.events.put(("exit",)))))
            threading.Thread(target=self.tray.run,daemon=True).start()
        except Exception:
            self.tray=None
            self.tray_button.configure(text="Minimizar janela")

    def hide(self):
        if self.tray:self.root.withdraw()
        else:self.root.iconify()

    def close(self):
        if self.exiting:return
        self.exiting=True
        self.save()
        self.worker.stop.set()
        if self.tray:
            try:self.tray.stop()
            except Exception:pass
        # Wait briefly without blocking the UI, allowing the BLE context to close.
        deadline=time.monotonic()+2
        def finish():
            if not self.worker.thread.is_alive() or time.monotonic()>=deadline:
                self.root.destroy()
            else:self.root.after(50,finish)
        finish()

def main():
    root=tk.Tk()
    App(root)
    root.mainloop()

if __name__=="__main__":
    main()
