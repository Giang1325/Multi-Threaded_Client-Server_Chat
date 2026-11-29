#!/usr/bin/env python3
"""
chat_gui.py - Giao dien do hoa (GUI) cho Multi-threaded Chat Client/Server.

Chay:   python3 gui/chat_gui.py <port> [ip]      (vi du: python3 gui/chat_gui.py 4444)
Can:    sudo apt install python3-tk  (WSL can WSLg de hien cua so)

Day la mot CLIENT moi, thay cho bin/client. Server C giu nguyen, khong sua gi.
Giao thuc dung y het README:
  - Tin dau tien: "<ten>\n" (2-31 byte, khong dau cach)
  - Tin thuong:   "<noi dung>\n"          -> server phat "<ten>: <noi dung>\n"
  - Gui file:     "/file <ten_file> <so_byte>\n" + dung <so_byte> byte nhi phan
  - Nhan file:    "/file <nguoi_gui> <ten_file> <so_byte>\n" + dung <so_byte> byte

4 y quan trong can hieu khi bao ve (tim [Y1]..[Y4] trong code):
  [Y1] Python noi chuyen duoc voi server C vi hai ben chi trao doi BYTE qua TCP.
  [Y2] Hai luong: luong nhan (chan o recv) va luong giao dien (vong lap su kien).
  [Y3] Hang doi queue.Queue giua hai luong (producer-consumer), vi Tkinter
       khong thread-safe.
  [Y4] Khoa send_lock: hai luong cung gui len mot socket thi phai loai tru tuong ho.
"""

import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog
from tkinter.scrolledtext import ScrolledText

FILE_MAX = 1024 * 1024      # 1 MB, giong MAX_FILE_SZ cua server
LINE_MAX = 2000             # server doc dong vao bo dem 2048 byte -> de du cho an toan
NAME_MIN, NAME_MAX = 2, 31  # giong NAME_MIN/NAME_MAX cua server
DOWNLOAD_DIR = "downloads"  # giong client C, da co trong .gitignore


def name_is_valid(name):
    """Ten nguoi dung: 2-31 BYTE (server dem bang strlen), khong co khoang trang."""
    n = len(name.encode("utf-8"))
    return NAME_MIN <= n <= NAME_MAX and not any(c.isspace() for c in name)


def file_name_is_safe(name):
    """Giong name_is_safe() trong client.c: chan '/', '..', ky tu dieu khien.
    Bat buoc kiem tra khi NHAN file, neu khong nguoi gui co the dat ten
    '../../.bashrc' va ghi de file ngoai thu muc downloads/."""
    if not name or len(name.encode("utf-8")) > 255 or name.startswith("."):
        return False
    return not any(c == "/" or c.isspace() or ord(c) < 32 or ord(c) == 127 for c in name)


def now():
    return time.strftime("%H:%M")


class ChatConnection:
    """Phan MANG, khong dung gi den Tkinter. Moi ket qua deu dua vao self.events."""

    def __init__(self, ip, port, name, events):
        self.events = events                 # [Y3] hang doi chung voi luong giao dien
        self.send_lock = threading.Lock()    # [Y4]
        # [Y1] create_connection = socket() + connect() nhu trong client.c
        self.sock = socket.create_connection((ip, port), timeout=5)
        self.sock.settimeout(None)           # sau khi ket noi: quay ve che do chan (blocking)
        self._send(name.encode("utf-8") + b"\n")

    # ---------- Gui ----------
    def _send(self, data):
        # [Y4] GUI gui tin, luong phu gui file: neu khong khoa, byte cua
        # tin nhan co the chen vao GIUA du lieu file -> server doc sai khung.
        # sendall (khong phai send) vi send co the chi gui duoc mot phan.
        with self.send_lock:
            self.sock.sendall(data)

    def send_text(self, text):
        self._send(text.encode("utf-8") + b"\n")

    def send_file(self, path):
        """Tra ve None neu gui xong, hoac chuoi bao loi. Chay o luong phu."""
        if not os.path.isfile(path):
            return "Không phải file thường"
        size = os.path.getsize(path)
        if size == 0:
            return "File rỗng, không gửi"
        if size > FILE_MAX:
            return f"File quá lớn ({size} byte), tối đa {FILE_MAX} byte"
        fname = os.path.basename(path)
        if not file_name_is_safe(fname):
            return "Tên file không hợp lệ (không dấu cách, không bắt đầu bằng '.')"
        with open(path, "rb") as f:          # "rb": doc nhi phan, giong fopen(path, "rb")
            data = f.read()
        header = f"/file {fname} {len(data)}\n".encode("utf-8")
        self._send(header + data)            # header + du lieu trong MOT lan giu khoa
        return None

    def close(self):
        # shutdown danh thuc recv dang chan o luong nhan (giong client.c)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    # ---------- Nhan (chay o luong rieng) ----------
    def start_receiver(self):
        # [Y2] daemon=True: dong cua so thi luong nay tu ket thuc theo tien trinh
        threading.Thread(target=self._recv_loop, daemon=True).start()

    def _recv_loop(self):
        buf = bytearray()                    # bo dem ghep dong, giong buf + len trong client.c

        def fill(n):
            """Doc them cho den khi buf co it nhat n byte. False neu mat ket noi."""
            while len(buf) < n:
                try:
                    chunk = self.sock.recv(65536)   # [Y2] lenh CHAN: luong nay ngu o day
                except OSError:
                    return False
                if not chunk:                       # recv tra 0 byte = server dong
                    return False
                buf.extend(chunk)
            return True

        while True:
            # TCP la dong byte: tim '\n' de tach tung tin
            nl = buf.find(b"\n")
            if nl < 0:
                if not fill(len(buf) + 1):
                    break
                continue
            line = bytes(buf[:nl]).rstrip(b"\r")
            del buf[:nl + 1]

            if line.startswith(b"/file "):
                parts = line.split(b" ")
                if len(parts) != 4 or not parts[3].isdigit():
                    self.events.put(("sys", "Dòng /file sai cú pháp, bỏ qua"))
                    continue
                sender = parts[1].decode("utf-8", "replace")
                fname = parts[2].decode("utf-8", "replace")
                size = int(parts[3])
                # Sau header la DU LIEU NHI PHAN: doc dung size byte, khong tach theo '\n'
                if not fill(size):
                    break
                data = bytes(buf[:size])
                del buf[:size]
                self._save_file(sender, fname, data)
            else:
                # [Y3] KHONG dung vao widget o day, chi dua vao hang doi
                self.events.put(("line", line.decode("utf-8", "replace")))

        self.events.put(("closed",))

    def _save_file(self, sender, fname, data):
        if not file_name_is_safe(fname):
            self.events.put(("sys", f"Bỏ file từ {sender}: tên \"{fname}\" không an toàn"))
            return
        os.makedirs(DOWNLOAD_DIR, exist_ok=True)
        path = os.path.join(DOWNLOAD_DIR, fname)
        try:
            with open(path, "wb") as f:      # ghi de neu trung ten, giong client C
                f.write(data)
            self.events.put(("file", f"{sender} đã gửi file {fname} ({len(data)} byte) → {path}"))
        except OSError as e:
            self.events.put(("sys", f"Không lưu được {path}: {e}"))


class ChatApp:
    """Phan GIAO DIEN. Moi ham o day chay tren luong giao dien (luong chinh)."""

    def __init__(self, root, conn, events, title):
        self.root, self.conn, self.events = root, conn, events
        root.title(f"Chat – {title}")
        root.geometry("640x460")

        # Thanh nhap pack TRUOC va dat o day (side="bottom"): neu pack o chat
        # truoc, o chat chiem het cho va thanh nhap bi day ra ngoai cua so.
        bar = tk.Frame(root)
        bar.pack(side="bottom", fill="x", padx=6, pady=(3, 6))
        self.entry = tk.Entry(bar, font=("DejaVu Sans", 11))
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.on_send())
        self.btn_send = tk.Button(bar, text="Gửi", width=8, command=self.on_send)
        self.btn_send.pack(side="left", padx=(6, 0))
        self.btn_file = tk.Button(bar, text="Gửi file", width=8, command=self.on_send_file)
        self.btn_file.pack(side="left", padx=(6, 0))

        self.chat = ScrolledText(root, state="disabled", wrap="word", font=("DejaVu Sans", 11))
        self.chat.pack(side="top", fill="both", expand=True, padx=6, pady=(6, 3))
        self.chat.tag_config("sys", foreground="#b36b00")   # tin he thong: cam
        self.chat.tag_config("me", foreground="#1a5fb4")    # tin cua minh: xanh duong
        self.chat.tag_config("file", foreground="#26a269")  # nhan file: xanh la

        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.entry.focus_set()
        self.show("Gõ /list để xem ai đang online, /quit để thoát.", "sys")
        self.poll_queue()

    def show(self, text, tag=None):
        if tag is None and text.startswith("*** "):
            tag = "sys"                      # tin he thong cua server
        self.chat.configure(state="normal")
        self.chat.insert("end", f"[{now()}] {text}\n", tag)
        self.chat.configure(state="disabled")
        self.chat.see("end")                 # tu cuon xuong tin moi nhat

    def on_send(self):
        text = self.entry.get().strip()
        if not text:
            return
        if text == "/quit":
            self.on_close()
            return
        if text.startswith("/file"):
            self.show("Dòng bắt đầu bằng /file dành riêng cho giao thức, hãy dùng nút Gửi file", "sys")
            return
        if len(text.encode("utf-8")) > LINE_MAX:
            self.show(f"Tin quá dài (tối đa {LINE_MAX} byte)", "sys")
            return
        try:
            self.conn.send_text(text)
        except OSError:
            self.show("Không gửi được: mất kết nối", "sys")
            return
        self.entry.delete(0, "end")
        if not text.startswith("/"):         # server khong gui lai tin cho chinh nguoi gui
            self.show(f"Bạn: {text}", "me")

    def on_send_file(self):
        path = filedialog.askopenfilename(title="Chọn file (tối đa 1 MB)")
        if not path:
            return
        self.btn_file.configure(state="disabled")
        # Gui 1 MB co the mat thoi gian -> lam o luong phu de cua so khong do.
        # Ket qua tra ve qua hang doi [Y3], khong goi widget tu luong phu.
        def worker():
            try:
                err = self.conn.send_file(path)
            except OSError:
                err = "mất kết nối"
            self.events.put(("sent", os.path.basename(path), err))
        threading.Thread(target=worker, daemon=True).start()

    def poll_queue(self):
        """[Y3] Consumer: lay su kien tu hang doi, chay tren luong giao dien."""
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "line":
                    self.show(ev[1])
                elif kind == "sys":
                    self.show("*** " + ev[1], "sys")
                elif kind == "file":
                    self.show("*** " + ev[1], "file")
                elif kind == "sent":
                    self.btn_file.configure(state="normal")
                    if ev[2] is None:
                        self.show(f"Bạn đã gửi file {ev[1]}", "me")
                    else:
                        self.show(f"*** Không gửi được {ev[1]}: {ev[2]}", "sys")
                elif kind == "closed":
                    self.show("*** Mất kết nối với server.", "sys")
                    for w in (self.entry, self.btn_send, self.btn_file):
                        w.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(50, self.poll_queue)  # hen 50 ms sau kiem tra tiep

    def on_close(self):
        self.conn.close()
        self.root.destroy()


def main():
    if len(sys.argv) not in (2, 3) or not sys.argv[1].isdigit():
        print("Cach dung: python3 gui/chat_gui.py <port> [ip]", file=sys.stderr)
        sys.exit(1)
    port = int(sys.argv[1])
    ip = sys.argv[2] if len(sys.argv) == 3 else "127.0.0.1"

    root = tk.Tk()
    root.withdraw()                          # an cua so chinh trong luc hoi ten
    while True:
        name = simpledialog.askstring("Đăng nhập", "Tên của bạn (2-31 ký tự, không dấu cách):", parent=root)
        if name is None:                     # bam Cancel
            sys.exit(0)
        if name_is_valid(name):
            break
        messagebox.showwarning("Tên không hợp lệ", "Tên dài 2-31 byte, không chứa dấu cách.", parent=root)

    events = queue.Queue()                   # [Y3] thread-safe, khong can tu khoa
    try:
        conn = ChatConnection(ip, port, name, events)
    except OSError as e:
        messagebox.showerror("Lỗi kết nối", f"Không kết nối được {ip}:{port}\n{e}", parent=root)
        sys.exit(1)

    conn.start_receiver()                    # [Y2] tao luong nhan
    ChatApp(root, conn, events, f"{name} @ {ip}:{port}")
    root.deiconify()
    root.mainloop()                          # [Y2] luong chinh = luong giao dien


if __name__ == "__main__":
    main()