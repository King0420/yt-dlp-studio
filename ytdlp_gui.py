# -*- coding: utf-8 -*-
"""
yt-dlp Studio — yt-dlp 的 Windows 图形界面客户端

特点：
  * 纯标准库实现（tkinter），无需额外安装 GUI 依赖
  * 内置 yt-dlp / ffmpeg 检测与一键下载
  * 多任务排队下载、实时进度 / 速度 / 剩余时间
  * 画质、音频、字幕、封面、元数据、Cookies、代理、限速等设置
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

APP_NAME = "yt-dlp Studio"
APP_VER = "1.3.8"

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if FROZEN else \
    os.path.dirname(os.path.abspath(__file__))


def _resolve_asset_dir():
    """打包成文件夹后 assets 可能在 exe 同级，也可能在 _internal 里。"""
    cands = []
    if FROZEN:
        cands.append(os.path.join(APP_DIR, "assets"))
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            cands.append(os.path.join(meipass, "assets"))
    cands.append(os.path.join(APP_DIR, "assets"))
    for p in cands:
        if os.path.isdir(p):
            return p
    return cands[-1]


BIN_DIR = os.path.join(APP_DIR, "bin")
ASSET_DIR = _resolve_asset_dir()
SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

YTDLP_RELEASE_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
YTDLP_URLS = [
    "https://gh-proxy.com/" + YTDLP_RELEASE_URL,
    YTDLP_RELEASE_URL,
]
YTDLP_LATEST_API = "https://api.github.com/repos/yt-dlp/yt-dlp/releases/latest"
# 版本号查询源：国内访问 GitHub API 常被墙 / 502，优先用 PyPI（与 yt-dlp 发行同步）
YTDLP_VER_URLS = [
    ("github", YTDLP_LATEST_API),
    ("github", "https://gh-proxy.com/" + YTDLP_LATEST_API),
    ("pypi", "https://pypi.org/pypi/yt-dlp/json"),
    ("pypi", "https://pypi.tuna.tsinghua.edu.cn/pypi/yt-dlp/json"),
]
FFMPEG_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip",
]
FFMPEG_VER_URLS = [
    "https://www.gyan.dev/ffmpeg/builds/release-version",
]
QJS_PINNED_VER = "0.18.0"
QJS_LATEST_API = "https://api.github.com/repos/quickjs-ng/quickjs/releases/latest"
QJS_VER_URLS = [
    QJS_LATEST_API,
    "https://gh-proxy.com/" + QJS_LATEST_API,
]


def qjs_download_urls(ver=None):
    """按版本拼 QuickJS 下载地址，镜像优先、GitHub 直连兜底。"""
    tag = "v" + ((ver or QJS_PINNED_VER).strip().lstrip("v"))
    base = ("https://github.com/quickjs-ng/quickjs/releases/download/%s/"
            "qjs-windows-x86_64.exe" % tag)
    return ["https://gh-proxy.com/" + base, base]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) yt-dlp-studio/1.2"}
UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

T = {
    "bg": "#0d0f14",
    "panel": "#151922",
    "panel_hi": "#1b2029",
    "panel_hi2": "#222834",
    "border": "#252b37",
    "border_hi": "#39424f",
    "text": "#e9edf5",
    "sub": "#8b95a7",
    "label": "#c6cedb",
    "muted": "#5f687a",
    "accent": "#ff4b4b",
    "accent_hi": "#ff6b6b",
    "accent_lo": "#d63a3a",
    "ok": "#31c48d",
    "warn": "#f5a524",
    "err": "#f05252",
    "blue": "#5b8def",
    "track": "#2b3444",
}

DEFAULT_SETTINGS = {
    "out_dir": "",
    "mode": "best",
    "audio_fmt": "mp3",
    "template": "%(title)s.%(ext)s",
    "subs": False,
    "thumb": False,
    "meta": False,
    "sponsor": False,
    "playlist": False,
    "win_names": True,
    "cookies": "无",
    "cookie_file": "",
    "proxy": "",
    "rate": "",
    "frags": "4",
    "parallel": "1",
    "adv_open": False,
    "log_open": False,
    "skip_ytdlp": "",
    "skip_ffmpeg": "",
}

COOKIE_CHOICES = ["无", "chrome", "edge", "firefox", "brave", "opera", "chromium", "vivaldi"]
AUDIO_CHOICES = ["mp3", "m4a", "opus", "flac", "wav"]
MODE_CHOICES = [("best", "最佳画质"), ("1080", "1080p"), ("720", "720p"),
                ("480", "480p"), ("audio", "仅音频")]


# ---------------------------------------------------------------- 工具函数
def human_size(n):
    try:
        n = float(n)
    except Exception:
        return "--"
    if n <= 0:
        return "--"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%.1f PB" % n


def parse_speed(text):
    m = re.match(r"([\d.]+)\s*([KMGT]?)i?B/s", (text or "").strip())
    if not m:
        return 0.0
    mult = {"": 1, "K": 1024.0, "M": 1024.0 ** 2, "G": 1024.0 ** 3, "T": 1024.0 ** 4}
    return float(m.group(1)) * mult.get(m.group(2), 1)


def parse_pct(text):
    m = re.search(r"([\d.]+)\s*%", text or "")
    return float(m.group(1)) if m else 0.0


def rr(canvas, x1, y1, x2, y2, r=10, **kw):
    """在 Canvas 上画圆角矩形（平滑多边形）"""
    r = max(0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kw)


def decode_line(raw):
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _ver_parts(text, limit=3):
    """把 2026.12.14 / 9.1.1 之类的版本号拆成数字元组，便于比较。"""
    out = []
    for n in re.findall(r"\d+", text or "")[:limit]:
        out.append(int(n))
    return tuple(out)


def _ver_newer(remote, local, limit=3):
    r, l = _ver_parts(remote, limit), _ver_parts(local, limit)
    if not r or not l:
        return False
    n = max(len(r), len(l))
    r += (0,) * (n - len(r))
    l += (0,) * (n - len(l))
    return r > l


def _domain_of(url):
    m = re.match(r"^[a-zA-Z][\w+.-]*://([^/?#]+)", url or "")
    d = (m.group(1) if m else "").lower()
    if d.startswith("www."):
        d = d[4:]
    return d


_BROWSER_PROCS = {
    "chrome": ("chrome.exe",),
    "edge": ("msedge.exe",),
    "firefox": ("firefox.exe",),
    "brave": ("brave.exe",),
    "opera": ("opera.exe",),
    "chromium": ("chrome.exe", "chromium.exe"),
    "vivaldi": ("vivaldi.exe",),
}


_BROWSER_LABELS = {"edge": "Edge", "chrome": "Chrome", "chromium": "Chromium",
                   "brave": "Brave", "vivaldi": "Vivaldi"}
_COOKIE_KEEP_DOMAINS = ("youtube.com", "youtu.be", "googlevideo.com", "google.com",
                        "googleusercontent.com", "gstatic.com", "ytimg.com", "ggpht.com")
AUTO_COOKIE_FILE = os.path.join(APP_DIR, "cookies_youtube.txt")
_MULTI_SUFFIXES = {
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn", "com.hk", "com.tw",
    "com.mo", "co.uk", "co.jp", "ne.jp", "co.kr", "com.au", "com.br", "com.sg",
    "com.my", "co.in", "com.tr", "com.mx", "com.ar", "co.nz", "co.za", "com.vn",
    "com.ph", "com.id", "co.th", "com.ua", "com.ru", "com.pl", "com.es", "com.fr",
    "com.de", "com.it", "com.nl", "com.se", "com.ca", "com.us", "com.pk", "com.eg",
    "com.sa", "com.ng", "com.bd", "co.il", "com.pe", "com.co", "com.cl", "com.ve",
}
_SITE_ALIASES = {
    "youtu.be": "youtube.com",
    "b23.tv": "bilibili.com",
    "bili2233.cn": "bilibili.com",
    "v.douyin.com": "douyin.com",
    "iesdouyin.com": "douyin.com",
    "twitter.com": "x.com",
}
# 网站主域 -> 下载时实际需要的 Cookie 域（跨子域 / 登录域 / CDN）
_SITE_COOKIE_GROUPS = {
    "youtube.com": ("youtube.com", "youtu.be", "googlevideo.com", "google.com",
                    "googleusercontent.com", "gstatic.com", "ytimg.com", "ggpht.com"),
    "bilibili.com": ("bilibili.com", "bilivideo.com", "b23.tv", "biliapi.net",
                     "hdslb.com", "bili2233.cn"),
    "douyin.com": ("douyin.com", "iesdouyin.com", "douyinvod.com", "bytedance.com",
                   "byteimg.com", "snssdk.com"),
    "x.com": ("x.com", "twitter.com", "twimg.com", "t.co"),
    "instagram.com": ("instagram.com", "cdninstagram.com"),
    "facebook.com": ("facebook.com", "fbcdn.net"),
    "tiktok.com": ("tiktok.com", "tiktokcdn.com", "ttwstatic.com", "musical.ly"),
    "weibo.com": ("weibo.com", "weibo.cn", "sinaimg.cn", "sina.com.cn"),
    "zhihu.com": ("zhihu.com", "zhimg.com"),
    "douban.com": ("douban.com", "doubanio.com"),
    "xiaohongshu.com": ("xiaohongshu.com", "xhscdn.com"),
}


def _host_of(url):
    try:
        u = url if "://" in url else "https://" + url
        return (urllib.parse.urlparse(u).hostname or "").lower().strip(".")
    except Exception:
        return ""


def _site_of_host(host):
    host = (host or "").lower().strip(".")
    if not host or re.fullmatch(r"\d+(?:\.\d+){3}", host):
        return host
    parts = [p for p in host.split(".") if p]
    if len(parts) < 2:
        return host
    last2 = ".".join(parts[-2:])
    if last2 in _MULTI_SUFFIXES and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last2


def site_key_for_url(url):
    """从链接取站点主域（bilibili.com / douyin.com / x.com 等），用于匹配 Cookie 与命名文件。"""
    host = _host_of(url)
    if not host:
        return ""
    site = _site_of_host(host)
    if host in ("youtu.be",) or host.endswith(".youtu.be"):
        site = "youtube.com"
    return _SITE_ALIASES.get(site, site)


def cookie_domains_for_url(url):
    key = site_key_for_url(url)
    if not key:
        return ()
    group = _SITE_COOKIE_GROUPS.get(key) or (key,)
    out = []
    for d in (key,) + tuple(group):
        if d and d not in out:
            out.append(d)
    return tuple(out)


def filter_cookies_by_domains(cookies, domains):
    domains = tuple(domains or ())
    if not domains:
        return []
    out = []
    for c in cookies or []:
        dom = (c.get("domain") or "").lower().strip(".")
        if not dom:
            continue
        if any(dom == a or dom.endswith("." + a) for a in domains):
            out.append(c)
    return out


def cookies_for_url(cookies, url):
    """取出与链接对应站点（含其登录域 / CDN 域）有关的 Cookie。"""
    return filter_cookies_by_domains(cookies, cookie_domains_for_url(url))


def cookie_file_for_url(url):
    key = site_key_for_url(url)
    if not key or key == "youtube.com":
        return AUTO_COOKIE_FILE
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("._") or "site"
    return os.path.join(APP_DIR, "cookies_%s.txt" % safe)


def site_label_for_url(url):
    key = site_key_for_url(url)
    if not key:
        return "YouTube"
    return {"youtube.com": "YouTube", "bilibili.com": "Bilibili", "douyin.com": "抖音",
            "x.com": "X (Twitter)", "youtube": "YouTube"}.get(key, key)


def cookies_look_logged_in(cookies, url):
    """粗略判断导出的 Cookie 里是否带登录态；拿不准时按有 Cookie 处理，避免误报。"""
    key = site_key_for_url(url)
    names = {(c.get("name") or "") for c in cookies or []}
    if key == "youtube.com":
        return any(n in ("LOGIN_INFO", "SAPISID", "__Secure-3PSID", "SID") for n in names)
    low = {n.lower() for n in names}
    common = ("sessdata", "sessionid", "session_id", "session", "sid", "token",
              "auth", "login", "uid", "dedeuserid", "bduss")
    if any(x in n for n in low for x in common):
        return True
    return bool(cookies)


def browser_executable(name):
    """定位 Edge / Chrome 等 Chromium 内核浏览器的可执行文件。"""
    name = (name or "").lower()
    pf = os.environ.get("PROGRAMFILES", r"C:\Program Files")
    pf86 = os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
    lad = os.environ.get("LOCALAPPDATA", "")
    cands = {
        "edge": [os.path.join(pf86, "Microsoft", "Edge", "Application", "msedge.exe"),
                 os.path.join(pf, "Microsoft", "Edge", "Application", "msedge.exe")],
        "chrome": [os.path.join(pf, "Google", "Chrome", "Application", "chrome.exe"),
                   os.path.join(pf86, "Google", "Chrome", "Application", "chrome.exe"),
                   os.path.join(lad, "Google", "Chrome", "Application", "chrome.exe")],
        "brave": [os.path.join(pf, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                  os.path.join(pf86, "BraveSoftware", "Brave-Browser", "Application", "brave.exe"),
                  os.path.join(lad, "BraveSoftware", "Brave-Browser", "Application", "brave.exe")],
        "chromium": [os.path.join(lad, "Chromium", "Application", "chrome.exe"),
                     os.path.join(pf, "Chromium", "Application", "chrome.exe")],
        "vivaldi": [os.path.join(lad, "Vivaldi", "Application", "vivaldi.exe"),
                    os.path.join(pf, "Vivaldi", "Application", "vivaldi.exe")],
    }.get(name, [])
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return None


def browser_user_data_dir(name):
    name = (name or "").lower()
    lad = os.environ.get("LOCALAPPDATA", "")
    ad = os.environ.get("APPDATA", "")
    return {
        "edge": os.path.join(lad, "Microsoft", "Edge", "User Data"),
        "chrome": os.path.join(lad, "Google", "Chrome", "User Data"),
        "brave": os.path.join(lad, "BraveSoftware", "Brave-Browser", "User Data"),
        "chromium": os.path.join(lad, "Chromium", "User Data"),
        "vivaldi": os.path.join(lad, "Vivaldi", "User Data"),
    }.get(name) or ""


def browser_profile(name):
    """返回 (用户数据目录, 配置目录名, Cookies 数据库路径)，优先最近使用的配置。"""
    base = browser_user_data_dir(name)
    if not base or not os.path.isdir(base):
        return None

    def find_db(prof):
        for parts in (("Network", "Cookies"), ("Cookies",)):
            p = os.path.join(base, prof, *parts)
            if os.path.isfile(p):
                return p
        return None

    last = "Default"
    try:
        with open(os.path.join(base, "Local State"), "r", encoding="utf-8") as f:
            last = ((json.load(f).get("profile") or {}).get("last_used") or "Default")
    except Exception:
        pass
    db = find_db(last)
    if db:
        return base, last, db
    best = None
    try:
        names = [n for n in os.listdir(base)
                 if n == "Default" or n.startswith("Profile ")]
    except Exception:
        names = []
    for nm in names:
        p = find_db(nm)
        if not p:
            continue
        try:
            mt = os.path.getmtime(p)
        except Exception:
            mt = 0
        if best is None or mt > best[0]:
            best = (mt, nm, p)
    if best:
        return base, best[1], best[2]
    return None


def pick_cookie_browser(pref):
    """选定要自动导出 Cookies 的浏览器；未指定时挑最近在用/最近更新的那个。"""
    pref = (pref or "").lower()
    supported = ("edge", "chrome", "brave", "chromium", "vivaldi")
    if pref in supported:
        return pref if browser_executable(pref) else None
    if pref in ("firefox", "opera"):
        return None
    best = None
    for b in supported:
        if not browser_executable(b):
            continue
        pr = browser_profile(b)
        if not pr:
            continue
        try:
            mt = os.path.getmtime(pr[2])
        except Exception:
            mt = 0
        if browser_process_running(b):
            mt += 10 ** 12
        if best is None or mt > best[0]:
            best = (mt, b)
    return best[1] if best else None


def close_browser_processes(name):
    """关闭指定浏览器：先正常关闭，超时后强制结束，返回是否已全部退出。"""
    procs = _BROWSER_PROCS.get((name or "").lower()) or ()
    if not procs:
        return True
    for pn in procs:
        try:
            subprocess.run(["taskkill", "/IM", pn, "/T"], timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW)
        except Exception:
            pass
    end = time.time() + 1.5
    while time.time() < end and browser_process_running(name):
        time.sleep(0.3)
    if browser_process_running(name):
        for pn in procs:
            try:
                subprocess.run(["taskkill", "/F", "/IM", pn, "/T"], timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=CREATE_NO_WINDOW)
            except Exception:
                pass
        end = time.time() + 3.5
        while time.time() < end and browser_process_running(name):
            time.sleep(0.3)
    return not browser_process_running(name)


def _keep_cookie_domain(domain):
    d = (domain or "").lower().lstrip(".")
    return any(d == x or d.endswith("." + x) for x in _COOKIE_KEEP_DOMAINS)


def write_cookies_txt(cookies, path):
    """把已按站点筛选好的 Cookie 写成 Netscape cookies.txt，返回写入条数。"""
    rows = []
    seen = set()
    for c in cookies or []:
        dom = (c.get("domain") or "").strip()
        name = (c.get("name") or "").replace("\t", "").replace("\r", "").replace("\n", "")
        val = (c.get("value") or "").replace("\t", " ").replace("\r", " ").replace("\n", " ")
        if not dom or not name or not val:
            continue
        key = (dom, c.get("path") or "/", name)
        if key in seen:
            continue
        seen.add(key)
        exp = c.get("expires", 0) or 0
        try:
            exp = int(exp) if (not c.get("session") and float(exp) > 0) else 0
        except Exception:
            exp = 0
        field = ("#HttpOnly_" if c.get("httpOnly") else "") + dom
        sub = "TRUE" if dom.startswith(".") else "FALSE"
        sec = "TRUE" if c.get("secure") else "FALSE"
        rows.append((dom, name, "\t".join([field, sub, c.get("path") or "/", sec,
                                           str(exp), name, val])))
    rows.sort(key=lambda r: (r[0], r[1]))
    lines = ["# Netscape HTTP Cookie File",
             "# 由 yt-dlp Studio 自动从浏览器导出，仅用于下载；含登录凭证请勿分享",
             ""]
    lines += [r[2] for r in rows]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)
    return len(rows)


def _netlog_cookie_events(raw):
    """从 Chromium NetLog 文本里解析 Cookie 事件，返回统一格式的 Cookie 列表。"""
    found = {}
    for line in raw.splitlines():
        s = line.strip()
        if not s.startswith('{"params"'):
            continue
        try:
            obj = json.loads(s.rstrip(","))
        except Exception:
            continue
        params = obj.get("params") or {}
        dom = params.get("domain") or ""
        name = params.get("name") or ""
        val = params.get("value")
        if not dom or not name or not isinstance(val, str) or not val:
            continue
        if "httponly" not in params and "httpOnly" not in params and "is_persistent" not in params:
            continue
        path = params.get("path") or "/"
        found[(dom, path, name)] = {
            "domain": dom,
            "name": name,
            "value": val,
            "path": path,
            "secure": bool(params.get("secure")),
            "httpOnly": bool(params.get("httponly") or params.get("httpOnly")),
            "session": not bool(params.get("is_persistent")),
            "expires": 0,
        }
    return list(found.values())


def capture_browser_cookies(browser, label, exe, base, prof_name, timeout=9.0):
    """让浏览器用真实配置以无头模式启动一次，从 NetLog 读取该配置里全部已解密的 Cookie。

    Chrome / Edge 127+ 的 Cookie 使用 App-Bound 加密，复制配置或用其他目录启动都解不开；
    136+ 又禁止对默认配置开启调试端口。这里不复制、不改配置、也不开调试端口：
    由浏览器自己加载真实配置并解密 Cookie，启动时 Cookie 库加载事件会写进临时
    NetLog（IncludeSensitive），解析后立刻删除日志文件。Cookie 按 URL 由调用方筛选。
    """
    netlog = os.path.join(tempfile.gettempdir(),
                          "ytdlp-netlog-%d-%d.json" % (os.getpid(), int(time.time() * 1000)))
    p = None
    raw = ""
    try:
        args = [exe, "--headless=new", "--disable-gpu", "--mute-audio",
                "--no-first-run", "--no-default-browser-check", "--disable-sync",
                "--disable-extensions", "--hide-scrollbars",
                "--disable-background-networking", "--disable-component-update",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--log-net-log=" + netlog,
                "--net-log-capture-mode=IncludeSensitive",
                "--user-data-dir=" + base, "--profile-directory=" + prof_name,
                "https://www.youtube.com/"]
        try:
            p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL,
                                 creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
        except Exception as ex:
            raise RuntimeError("无法启动 %s 的无头进程：%s" % (label, ex))
        deadline = time.time() + timeout
        started = time.time()
        cookies = []
        last_n = -1
        stable_since = None
        while time.time() < deadline:
            time.sleep(0.25)
            try:
                with open(netlog, "rb") as f:
                    raw = f.read().decode("utf-8", "replace")
            except Exception:
                raw = ""
            cookies = _netlog_cookie_events(raw)
            n = len(cookies)
            if n:
                if n != last_n:
                    last_n = n
                    stable_since = time.time()
                elif stable_since and time.time() - stable_since >= 0.9:
                    break
            elif p.poll() is not None and time.time() > started + 1.0:
                break
        if not cookies:
            if p.poll() is not None and not raw:
                raise RuntimeError("%s 未能启动无头模式（错误码 %s）：请确认浏览器已完全退出、"
                                   "配置未被占用，或被杀毒软件拦截" % (label, p.returncode))
            raise RuntimeError("没有从 %s 读取到任何 Cookie：请确认 %s 里已登录要下载的网站，"
                               "且浏览器已完全退出后重试" % (label, label))
        return cookies
    finally:
        if p is not None:
            try:
                p.wait(timeout=0.6)
            except Exception:
                if p.poll() is None:
                    try:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], timeout=5,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
                    except Exception:
                        pass
            try:
                p.wait(timeout=1.5)
            except Exception:
                pass
        for _ in range(5):
            try:
                if os.path.exists(netlog):
                    os.remove(netlog)
                break
            except Exception:
                time.sleep(0.2)


def collect_browser_cookies(browser, label, exe, base, prof_name, was_running,
                            timeout=9.0, log=None):
    """关闭浏览器（若在运行）→ 无头读取全部 Cookie → 重新打开浏览器并恢复标签页。"""
    restore = False
    try:
        if was_running:
            if log:
                log("正在临时关闭 %s 以读取 Cookies…" % label)
            if not close_browser_processes(browser):
                raise RuntimeError("无法关闭 %s，请手动完全退出（含后台/托盘进程）后重试" % label)
            restore = True
            time.sleep(0.4)
        if log:
            log("正在通过 %s 读取 Cookies（约需几秒）…" % label)
        return capture_browser_cookies(browser, label, exe, base, prof_name, timeout=timeout)
    finally:
        if restore:
            end = time.time() + 4.0
            while time.time() < end and browser_process_running(browser):
                time.sleep(0.3)
            try:
                subprocess.Popen([exe, "--restore-last-session"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 stdin=subprocess.DEVNULL, close_fds=True)
            except Exception:
                pass


def browser_process_running(name):
    """判断浏览器是否还在运行：浏览器开着时 Cookie 数据库被占用，yt-dlp 读不了。"""
    if not IS_WIN:
        return False
    procs = _BROWSER_PROCS.get((name or "").lower())
    if not procs:
        return False
    try:
        r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           creationflags=CREATE_NO_WINDOW, timeout=8)
        txt = (r.stdout or b"").decode("mbcs", "replace").lower()
        return any('"%s"' % p in txt for p in procs)
    except Exception:
        return False


# 链接里不会出现的字符：空白、中文、中文标点、引号括号等
_URL_STOP = r"\s<>\"'\)\]\}，。！？、；：""''（）【】《》「」『』…—·￥　\u4e00-\u9fff"
_URL_SCHEME_RE = re.compile(r"https?://[^" + _URL_STOP + r"]+", re.I)
_URL_BARE_RE = re.compile(
    r"(?<![A-Za-z0-9@._/-])"
    r"((?:[A-Za-z0-9-]+\.)+(?:com|cn|net|org|tv|me|be|to|ly|io|cc|app|link|video|info)"
    r"(?:/[^" + _URL_STOP + r"]*)?)", re.I)
_TRAIL_PUNCT = ".,;:!?)]}\"'"


def _clean_url(u):
    u = (u or "").strip().strip("\"'")
    while u and u[-1] in _TRAIL_PUNCT:
        # 成对的右括号保留
        if u[-1] == ")" and u.count("(") >= u.count(")"):
            break
        u = u[:-1]
    return u


def extract_urls(text):
    """从任意分享文案里按出现顺序提取网址（可能夹带汉字介绍、表情、口令）。"""
    if not text:
        return []
    s = (text or "").replace("\u200b", "").replace("\ufeff", "").replace("\r", " ")
    found, spans = [], []
    for m in _URL_SCHEME_RE.finditer(s):
        found.append((m.start(), _clean_url(m.group(0))))
        spans.append((m.start(), m.end()))
    for m in _URL_BARE_RE.finditer(s):
        if any(a <= m.start() < b for a, b in spans):
            continue
        found.append((m.start(), _clean_url("https://" + m.group(1))))
    out, seen = [], set()
    for _, u in sorted(found, key=lambda x: x[0]):
        if u and u not in seen:
            seen.add(u)
            out.append(u)
    return out


def extract_url(text):
    """只取第一个网址；识别不出返回空字符串。"""
    urls = extract_urls(text)
    return urls[0] if urls else ""


def is_douyin_url(url):
    d = _domain_of(url)
    d = d.split(":")[0]
    return any(d == x or d.endswith("." + x) for x in ("douyin.com", "iesdouyin.com"))


def fmt_speed(bps):
    """与 yt-dlp 的进度文本格式保持一致，便于状态栏 parse_speed 解析。"""
    try:
        bps = float(bps)
    except Exception:
        return ""
    if bps <= 0:
        return ""
    for unit, div in (("GiB/s", 1024.0 ** 3), ("MiB/s", 1024.0 ** 2), ("KiB/s", 1024.0)):
        if bps >= div:
            return "%.1f%s" % (bps / div, unit)
    return "%dB/s" % int(bps)


def find_js_runtimes():
    """查找 yt-dlp 可用的 JS 运行时（YouTube 需要）。

    只认软件目录 bin\\ 里的：qjs.exe（QuickJS，随软件自动下载），
    以及用户自己放进 bin\\ 的 deno.exe / node.exe / bun.exe。
    不去 PATH / C 盘找系统里的运行时，避免用到版本不对的那一份。
    """
    out = []
    for name, exe in (("quickjs", "qjs.exe"), ("deno", "deno.exe"),
                      ("node", "node.exe"), ("bun", "bun.exe")):
        try:
            p = os.path.join(BIN_DIR, exe)
            if not os.path.isfile(p):
                continue
            if name == "node":
                # 太旧的 node 反而会让 yt-dlp 报错，要求 >= 20
                r = subprocess.run([p, "-v"], stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, timeout=8,
                                   creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
                m = re.search(r"v(\d+)", (r.stdout or b"").decode("utf-8", "replace"))
                if not m or int(m.group(1)) < 20:
                    continue
            out.append("%s:%s" % (name, BIN_DIR))
        except Exception:
            continue
    return out


# ---------------------------------------------------------------- 迷你 WebSocket / CDP
class MiniWS(object):
    """标准库实现的 WebSocket 客户端，只用于本地 Edge/Chrome 的调试协议。"""

    def __init__(self, url, timeout=30):
        rest = url.split("ws://", 1)[1]
        hostport, path = rest.split("/", 1)
        host, port = hostport.rsplit(":", 1)
        self.s = socket.create_connection((host, int(port)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise RuntimeError("浏览器调试协议握手失败")
            buf += chunk
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.mid = 0
        self.pending = []

    def send(self, method, params=None):
        self.mid += 1
        mid = self.mid
        data = json.dumps({"id": mid, "method": method, "params": params or {}}).encode()
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))
        return mid

    def _read_exact(self, n):
        while len(self.buf) < n:
            chunk = self.s.recv(65536)
            if not chunk:
                raise EOFError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_msg(self):
        while True:
            b1, b2 = self._read_exact(2)
            op = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read_exact(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read_exact(8))[0]
            payload = self._read_exact(ln)
            if op == 0x1:
                return json.loads(payload.decode("utf-8"))
            if op == 0x9:
                self.s.sendall(b"\x8a\x80" + os.urandom(4))
            elif op == 0x8:
                raise EOFError("连接已关闭")

    def call(self, method, params=None, timeout=30):
        mid = self.send(method, params)
        self.s.settimeout(timeout)
        while True:
            m = self.recv_msg()
            if m.get("id") == mid:
                return m
            self.pending.append(m)

    def poll_event(self, timeout=0.5):
        if self.pending:
            return self.pending.pop(0)
        self.s.settimeout(timeout)
        try:
            m = self.recv_msg()
        except socket.timeout:
            return None
        if "id" in m and "method" not in m:
            return None
        return m

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


def find_browser():
    """找一个可用于无头解析的本机浏览器（Edge 优先）。"""
    cands = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if not base:
            continue
        cands.append(os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"))
        cands.append(os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"))
    for p in cands:
        if os.path.isfile(p):
            return p
    return None


def safe_filename(name, maxlen=80):
    name = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", " ", name or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > maxlen:
        name = name[:maxlen].rstrip(" .")
    return name or "抖音视频"


def free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def douyin_pick_media(detail, mode="best"):
    """从抖音 aweme_detail 里挑一个合适的视频直链。返回 (url, title, author, height) 或 None。"""
    video = detail.get("video") or {}
    author = ((detail.get("author") or {}).get("nickname") or "")
    title = (detail.get("desc") or "").strip()
    limit = {"best": None, "1080": 1080, "720": 720, "480": 480, "audio": None}.get(mode)
    cands = []

    def add(pa, br=0):
        if not isinstance(pa, dict):
            return
        urls = [u for u in (pa.get("url_list") or [])
                if isinstance(u, str) and u.startswith("http")]
        if not urls:
            return
        cands.append({"url": urls[0], "height": int(pa.get("height") or 0),
                      "br": int(br or 0), "size": int(pa.get("data_size") or 0)})

    for br in video.get("bit_rate") or []:
        if isinstance(br, dict):
            add(br.get("play_addr"), br.get("bit_rate"))
    for key in ("play_addr", "play_addr_h264", "download_addr"):
        add(video.get(key))
    uniq, seen = [], set()
    for c in cands:
        if c["url"] in seen:
            continue
        seen.add(c["url"])
        uniq.append(c)
    if not uniq:
        return None
    if limit:
        ok = [c for c in uniq if 0 < c["height"] <= limit]
        pool = ok or [min(uniq, key=lambda c: c["height"] or 9999)]
    else:
        pool = uniq
    pool.sort(key=lambda c: (c["height"], c["br"], c["size"]), reverse=True)
    best = pool[0]
    return best["url"], title, author, best["height"]


def audio_encode_args(fmt):
    return {"mp3": ["-c:a", "libmp3lame", "-q:a", "0"],
            "m4a": ["-c:a", "aac", "-b:a", "192k"],
            "opus": ["-c:a", "libopus", "-b:a", "128k"],
            "flac": ["-c:a", "flac"],
            "wav": ["-c:a", "pcm_s16le"]}.get(fmt, ["-c:a", "libmp3lame", "-q:a", "0"])


def default_out_dir():
    home = os.path.expanduser("~")
    for name in ("Downloads", "下载"):
        p = os.path.join(home, name)
        if os.path.isdir(p):
            return p
    return home


def open_path(path, select=False):
    try:
        if not path:
            return
        if select and os.path.isfile(path) and IS_WIN:
            subprocess.Popen('explorer /select,"%s"' % path.replace("/", "\\"))
        else:
            os.startfile(path if os.path.exists(path) else os.path.dirname(path))
    except Exception:
        pass


def _enable_dpi_awareness():
    """必须在创建 Tk 之前调用，否则高分屏下界面会被拉伸发虚"""
    if not IS_WIN:
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


_enable_dpi_awareness()


# ---------------------------------------------------------------- 自绘控件
class SlimScrollbar(tk.Canvas):
    """细长圆角滚动条：滑块醒目、可拖动、内容不满一屏时自动隐藏。"""

    def __init__(self, master, command=None, app=None, surface=None, width=None):
        self.app = app
        self.command = command
        self.surface = surface or T["panel"]
        self.w = app.px(width or 10)
        super().__init__(master, width=self.w, height=app.px(60), bg=self.surface,
                         highlightthickness=0, bd=0)
        self._first = 0.0
        self._last = 1.0
        self._hover = False
        self._drag_off = None
        self.bind("<Configure>", lambda e: self._paint())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)

    def set(self, first, last):
        try:
            first, last = float(first), float(last)
        except Exception:
            return
        first = max(0.0, min(1.0, first))
        last = max(first, min(1.0, last))
        if abs(first - self._first) < 1e-4 and abs(last - self._last) < 1e-4:
            return
        self._first, self._last = first, last
        self._paint()

    def _scrollable(self):
        return (self._last - self._first) < 0.999 and self.winfo_height() > self.app.px(24)

    def _thumb_geom(self):
        h = self.winfo_height()
        pad = self.app.px(2)
        travel = max(1, h - 2 * pad)
        span = max(1e-6, self._last - self._first)
        th = max(self.app.px(30), int(round(travel * span)))
        th = min(th, travel)
        avail = max(0, travel - th)
        denom = max(1e-6, 1.0 - span)
        frac = max(0.0, min(1.0, self._first / denom))
        return pad + int(round(avail * frac)), th  # 滑块顶端 y, 滑块高度

    def _paint(self):
        self.delete("all")
        w, h = self.w, self.winfo_height()
        if h <= 8 or not self._scrollable():
            return
        # 轨道（更深） + 滑块（明显亮于轨道）
        tpad = self.app.px(3)
        rr(self, tpad, tpad, w - tpad, h - tpad, (w - 2 * tpad) / 2.0,
           fill=T["track"], outline="")
        top, th = self._thumb_geom()
        color = T["label"] if self._drag_off is not None else (
            T["sub"] if self._hover else T["muted"])
        epad = self.app.px(1)
        rr(self, epad, top, w - epad, top + th, (w - 2 * epad) / 2.0,
           fill=color, outline="")

    def _on_enter(self, _e):
        self._hover = True
        self._paint()

    def _on_leave(self, _e):
        self._hover = False
        if self._drag_off is None:
            self._paint()

    def _on_press(self, e):
        if not self._scrollable():
            return
        top, th = self._thumb_geom()
        if top <= e.y <= top + th:
            self._drag_off = e.y - top
            self._paint()
        elif self.command:
            self.command("scroll", -1 if e.y < top else 1, "pages")

    def _on_drag(self, e):
        if self._drag_off is None or not self._scrollable():
            return
        h = self.winfo_height()
        top, th = self._thumb_geom()
        pad = self.app.px(2)
        avail = max(1, h - 2 * pad - th)
        new_top = max(pad, min(h - pad - th, e.y - self._drag_off))
        frac = (new_top - pad) / float(avail)
        span = max(1e-6, self._last - self._first)
        if self.command:
            self.command("moveto", max(0.0, min(1.0, frac * (1.0 - span))))
        self._paint()

    def _on_release(self, _e):
        self._drag_off = None
        self._paint()


class RButton(tk.Canvas):
    """圆角按钮，支持 solid / ghost / soft 三种样式"""

    def __init__(self, master, text, command=None, app=None, width=None, height=36,
                 radius=10, style="soft", font=None, surface=None, pad=16, glyph=None):
        self.app = app
        self.surface = surface or T["panel"]
        self.font = font or (app.FONT, 10)
        f = tkfont.Font(font=self.font)
        h = height
        w = width if width is not None else (f.measure(text) + pad * 2 + (app.px(16) if glyph else 0))
        super().__init__(master, width=w, height=h, bg=self.surface,
                         highlightthickness=0, bd=0, cursor="hand2")
        self.w, self.h = w, h
        self.radius = app.px(radius) if app else radius
        self.text = text
        self.glyph = glyph
        self.style = style
        self.command = command
        self.enabled = True
        self._hover = False
        self._down = False
        self._font = self.font
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._paint()

    # -- 颜色表
    def _colors(self):
        st = self.style
        if not self.enabled:
            return T["panel_hi"], T["muted"], T["border"]
        if st == "solid":
            bg = T["accent_hi"] if (self._hover or self._down) else T["accent"]
            return bg, "#ffffff", ""
        if st == "ghost":
            bg = T["panel_hi2"] if (self._hover or self._down) else self.surface
            return bg, T["text"] if self._hover else T["sub"], T["border"] if not self._hover else T["border_hi"]
        if st == "danger":
            bg = "#ff6b6b" if (self._hover or self._down) else T["err"]
            return bg, "#ffffff", ""
        bg = T["panel_hi2"] if (self._hover or self._down) else T["panel_hi"]
        return bg, T["text"], T["border"]

    def _paint(self):
        self.delete("all")
        bg, fg, border = self._colors()
        x2, y2 = self.w - 1, self.h - 1
        rr(self, 0, 0, x2, y2, self.radius, fill=bg,
           outline=border if border else bg, width=1)
        label = (self.glyph + " " + self.text) if self.glyph else self.text
        self.create_text(self.w / 2.0, self.h / 2.0 + (1 if self._down else 0),
                         text=label, fill=fg, font=self._font)

    # -- 事件
    def _on_enter(self, _e):
        if not self.enabled:
            return
        self._hover = True
        self._paint()

    def _on_leave(self, _e):
        self._hover = False
        self._down = False
        self._paint()

    def _on_press(self, _e):
        if not self.enabled:
            return
        self._down = True
        self._paint()

    def _on_release(self, e):
        if not self.enabled:
            return
        was = self._down
        self._down = False
        self._paint()
        if was and 0 <= e.x <= self.w and 0 <= e.y <= self.h and self.command:
            self.command()

    def set_text(self, text, glyph=None):
        self.text = text
        if glyph is not None:
            self.glyph = glyph
        self._paint()

    def set_enabled(self, flag):
        self.enabled = bool(flag)
        self.configure(cursor="hand2" if flag else "arrow")
        self._paint()

    def resize(self, width=None, height=None):
        if width:
            self.w = width
            self.configure(width=width)
        if height:
            self.h = height
            self.configure(height=height)
        self._paint()


class Segmented(tk.Canvas):
    """分段选择器"""

    def __init__(self, master, options, value, command=None, app=None,
                 height=34, surface=None):
        self.app = app
        self.options = options                      # [(value, label)]
        self.value = value
        self.command = command
        self.surface = surface or T["panel"]
        self.font = (app.FONT, 10, "bold")
        f = tkfont.Font(font=self.font)
        self.pad = app.px(16)
        self.h = app.px(height)
        widths = [f.measure(lbl) + self.pad * 2 for _, lbl in options]
        self.total_w = sum(widths)
        self.segs = []
        x = 0
        for (val, lbl), w in zip(options, widths):
            self.segs.append((val, lbl, x, w))
            x += w
        super().__init__(master, width=self.total_w, height=self.h,
                         bg=self.surface, highlightthickness=0, bd=0, cursor="hand2")
        self._font = self.font
        self._hover = None
        self._paint()
        self.bind("<Button-1>", self._on_click)
        self.bind("<Motion>", self._on_motion)

    def _paint(self):
        self.delete("all")
        rr(self, 0, 0, self.total_w - 1, self.h - 1, self.app.px(9),
           fill=T["panel_hi"], outline=T["border"], width=1)
        for val, lbl, x, w in self.segs:
            selected = (val == self.value)
            if selected:
                rr(self, x + self.app.px(3), self.app.px(3), x + w - self.app.px(3),
                   self.h - self.app.px(3), self.app.px(7), fill=T["accent"], outline="")
                fg = "#ffffff"
            else:
                fg = T["text"] if self._hover == val else T["sub"]
            self.create_text(x + w / 2.0, self.h / 2.0, text=lbl, fill=fg, font=self._font)

    def _hit(self, x):
        for val, lbl, sx, w in self.segs:
            if sx <= x <= sx + w:
                return val
        return None

    def _on_click(self, e):
        val = self._hit(e.x)
        if val and val != self.value:
            self.set_value(val)
            if self.command:
                self.command(val)

    def _on_motion(self, e):
        val = self._hit(e.x)
        if val != self._hover:
            self._hover = val
            self._paint()

    def set_value(self, val):
        self.value = val
        self._paint()


class Chip(tk.Canvas):
    """顶部状态标签"""

    def __init__(self, master, text, app, command=None, surface=None,
                 tone="muted", height=28):
        self.app = app
        self.text = text
        self.tone = tone
        self.surface = surface or T["bg"]
        self.font = (app.FONT, 9)
        self.h = app.px(height)
        self.command = command
        f = tkfont.Font(font=self.font)
        self._f = f
        w = f.measure(text) + app.px(38)
        super().__init__(master, width=w, height=self.h, bg=self.surface,
                         highlightthickness=0, bd=0, cursor="hand2" if command else "arrow")
        self.w = w
        self.bind("<Button-1>", lambda e: self.command() if self.command else None)
        self._paint()

    def _paint(self):
        self.delete("all")
        tone = {"ok": T["ok"], "warn": T["warn"], "err": T["err"],
                "muted": T["muted"], "blue": T["blue"]}.get(self.tone, T["muted"])
        x1, x2 = self.app.px(10), self.w - self.app.px(10)
        cy = self.h / 2.0
        dot = self.app.px(6)
        self.create_oval(x1, cy - dot / 2, x1 + dot, cy + dot / 2, fill=tone, outline="")
        self.create_text(x1 + dot + self.app.px(6), cy + 1, text=self.text, anchor="w",
                         fill=T["sub"], font=(self.app.FONT, 9))

    def set(self, text, tone=None):
        self.text = text
        if tone:
            self.tone = tone
        w = self._f.measure(text) + self.app.px(38)
        if w != self.w:
            self.w = w
            self.configure(width=w)
        self._paint()


class Card(tk.Frame):
    def __init__(self, master, app):
        super().__init__(master, bg=T["panel"], highlightbackground=T["border"],
                         highlightthickness=1, bd=0)


# ---------------------------------------------------------------- 队列行
class TaskRow(tk.Frame):
    def __init__(self, master, app, task):
        super().__init__(master, bg=T["panel_hi"], highlightbackground=T["border"],
                         highlightthickness=1, bd=0)
        self.app = app
        self.task = task
        task.row = self
        self._full_title = ""
        self._state = "queued"

        pad = app.px(10)
        self.grid_columnconfigure(1, weight=1)

        # 图标
        self.badge = tk.Canvas(self, width=app.px(34), height=app.px(34),
                               bg=T["panel_hi"], highlightthickness=0)
        self.badge.grid(row=0, column=0, rowspan=2, padx=(pad, app.px(10)),
                        pady=(pad, 0), sticky="n")
        self._draw_badge()

        # 标题
        self.lbl_title = tk.Label(self, text="等待中…", bg=T["panel_hi"], fg=T["text"],
                                  font=app.f_title, anchor="w", justify="left")
        self.lbl_title.grid(row=0, column=1, sticky="ew", pady=(pad, 0))

        # 元信息
        self.lbl_meta = tk.Label(self, text=task.short_url(), bg=T["panel_hi"],
                                 fg=T["muted"], font=(app.FONT, 9), anchor="w")
        self.lbl_meta.grid(row=1, column=1, sticky="ew")

        # 右侧状态
        self.lbl_pct = tk.Label(self, text="--", bg=T["panel_hi"], fg=T["sub"],
                                font=(app.FONT, 12, "bold"), anchor="e", width=6)
        self.lbl_pct.grid(row=0, column=2, sticky="e", padx=(app.px(10), 0), pady=(pad, 0))
        self.lbl_state = tk.Label(self, text="排队中", bg=T["panel_hi"], fg=T["muted"],
                                  font=(app.FONT, 9), anchor="e")
        self.lbl_state.grid(row=1, column=2, sticky="e", padx=(app.px(10), 0))

        # 操作按钮：打开目录 / 取消 / 删除
        btns = tk.Frame(self, bg=T["panel_hi"])
        btns.grid(row=0, column=3, rowspan=2, padx=(app.px(10), pad), pady=(pad, 0),
                  sticky="ne")
        self.btn_open = RButton(btns, "↗", command=self._open_dir, app=app,
                                width=app.px(30), height=app.px(26), radius=7,
                                style="soft", surface=T["panel_hi"], pad=4,
                                font=(app.FONT, 9))
        self.btn_open.pack(side="left")
        self.btn_retry = RButton(btns, "重新下载", command=self._on_retry, app=app,
                                 width=app.px(62), height=app.px(26), radius=7,
                                 style="soft", surface=T["panel_hi"], pad=4,
                                 font=(app.FONT, 9))
        self.btn_cancel = RButton(btns, "取消", command=self._on_cancel, app=app,
                                  width=app.px(46), height=app.px(26), radius=7,
                                  style="soft", surface=T["panel_hi"], pad=4,
                                  font=(app.FONT, 9))
        self.btn_cancel.pack(side="left", padx=(app.px(5), 0))
        self.btn_del = RButton(btns, "删除", command=self._on_delete, app=app,
                               width=app.px(46), height=app.px(26), radius=7,
                               style="soft", surface=T["panel_hi"], pad=4,
                               font=(app.FONT, 9))
        self.btn_del.pack(side="left", padx=(app.px(5), 0))
        self.btn_action = self.btn_cancel   # 兼容旧引用

        # 进度条
        self.bar = tk.Canvas(self, height=app.px(5), bg=T["panel_hi"],
                             highlightthickness=0)
        self.bar.grid(row=2, column=1, columnspan=2, sticky="ew",
                      pady=(app.px(6), pad), padx=(0, app.px(4)))
        self.bar.bind("<Configure>", lambda e: self._draw_bar())
        self._pct = 0.0
        self._draw_bar()

        self.bind("<Configure>", self._on_configure)
        self.bind("<Double-Button-1>", lambda _e: self._open_dir())

    # ---------- 绘制
    def _draw_badge(self):
        self.badge.delete("all")
        c = self.badge
        s = self.app.px(34)
        accent = T["blue"] if self.task.is_audio else T["accent"]
        rr(c, 1, 1, s - 1, s - 1, self.app.px(10), fill=T["panel_hi2"], outline="")
        glyph = "♪" if self.task.is_audio else "▶"
        c.create_text(s / 2.0, s / 2.0 + 1, text=glyph, fill=accent,
                      font=("Segoe UI Symbol", self.app.px(13)))

    def _draw_bar(self):
        self.bar.delete("all")
        w = self.bar.winfo_width()
        h = self.app.px(5)
        if w <= 2:
            return
        r = h / 2.0
        rr(self.bar, 0, 0, w - 1, h - 1, r, fill=T["track"], outline="")
        if self._pct > 0:
            fw = max(h, (w - 1) * self._pct / 100.0)
            color = T["ok"] if self._state == "done" else (
                T["err"] if self._state == "error" else (
                    T["warn"] if self._state in ("post", "cancel") else T["accent"]))
            rr(self.bar, 0, 0, fw, h - 1, r, fill=color, outline="")

    def _on_configure(self, _e):
        avail = max(80, self.winfo_width() - self.app.px(220))
        t = self.app.truncate(self.app.f_title, self._full_title or "等待中…", avail)
        if self.lbl_title.cget("text") != t:
            self.lbl_title.configure(text=t)

    # ---------- 状态
    def set_title(self, title, meta=None):
        self._full_title = title or ""
        if meta:
            self.lbl_meta.configure(text=meta)
        self._on_configure(None)

    def set_meta(self, text):
        self.lbl_meta.configure(text=text)

    def set_progress(self, pct, speed=None, eta=None, total=None):
        self._pct = max(0.0, min(100.0, pct))
        self.lbl_pct.configure(text="%.1f%%" % self._pct)
        parts = []
        if speed:
            parts.append(speed)
        if eta and eta not in ("Unknown", "N/A", "NA"):
            parts.append("剩余 " + eta)
        if total and total not in ("NA", "N/A"):
            parts.append(total)
        if parts:
            self.set_meta(" · ".join(parts))
        self._draw_bar()

    def set_state(self, state, text=None):
        self._state = state
        colors = {"queued": T["muted"], "running": T["accent"], "post": T["warn"],
                  "done": T["ok"], "error": T["err"], "cancel": T["muted"]}
        labels = {"queued": "排队中", "running": "下载中", "post": "处理中",
                  "done": "已完成", "error": "失败", "cancel": "已取消"}
        self.lbl_state.configure(text=text or labels.get(state, state),
                                 fg=colors.get(state, T["sub"]))
        if state == "done":
            self.lbl_pct.configure(text="100%", fg=T["ok"])
            self._pct = 100.0
        elif state == "error":
            self.lbl_pct.configure(fg=T["err"])
        elif state == "cancel":
            self.lbl_pct.configure(fg=T["muted"])
        else:
            self.lbl_pct.configure(fg=T["sub"])
        if state in ("done", "error", "cancel"):
            self.btn_cancel.set_enabled(False)
        else:
            self.btn_cancel.set_enabled(True)
        self._show_retry(state == "error")
        self._draw_bar()

    def _show_retry(self, flag):
        if flag:
            if not self.btn_retry.winfo_manager():
                self.btn_retry.pack(side="left", padx=(self.app.px(5), 0),
                                    after=self.btn_open)
        elif self.btn_retry.winfo_manager():
            self.btn_retry.pack_forget()

    def reset(self):
        """失败任务重新排队时恢复初始显示。"""
        self._pct = 0.0
        self._state = "queued"
        self._full_title = ""
        self.lbl_title.configure(text="等待中…")
        self.lbl_meta.configure(text=self.task.short_url())
        self.lbl_pct.configure(text="--", fg=T["sub"])
        self.lbl_state.configure(text="排队中", fg=T["muted"])
        self._draw_badge()
        self._show_retry(False)
        self.btn_cancel.set_enabled(True)
        self._draw_bar()

    def _open_dir(self):
        t = self.task
        target = t.out_file if (t.out_file and os.path.exists(t.out_file)) else \
            t.opts.get("out_dir", "")
        open_path(target, select=bool(t.out_file and os.path.exists(t.out_file)))

    def _on_cancel(self):
        self.app.cancel_task(self.task)

    def _on_retry(self):
        self.app.retry_task(self.task)

    def _on_delete(self):
        self.app.remove_task(self.task)

    def _on_action(self):
        st = self.task.state
        if st in ("done", "error"):
            self._open_dir()
        elif st == "cancel":
            self._on_delete()
        else:
            self._on_cancel()


# ---------------------------------------------------------------- 任务
class Task(object):
    def __init__(self, tid, url, opts):
        self.tid = tid
        self.url = url
        self.opts = opts
        self.state = "queued"
        self.pct = 0.0
        self.speed = ""
        self.eta = ""
        self.total = ""
        self.title = ""
        self.proc = None
        self.cancel_flag = False
        self.errors = []
        self.out_file = ""
        self.item_cur = 0
        self.item_total = 0
        self.row = None
        self.is_audio = (opts.get("mode") == "audio")
        self.domain = _domain_of(url)
        self.is_douyin = is_douyin_url(url)
        self.auto_cookie_tried = False

    def short_url(self):
        u = self.url
        u = re.sub(r"^https?://", "", u)
        u = re.sub(r"^www\.", "", u)
        return self.app_truncate(u, 78)

    @staticmethod
    def app_truncate(s, n):
        return s if len(s) <= n else s[:n - 1] + "…"


# ---------------------------------------------------------------- 主窗口
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.title(APP_NAME)
        self.configure(bg=T["bg"])

        try:
            self.S = max(1.0, self.winfo_fpixels("1i") / 96.0)
        except Exception:
            self.S = 1.0

        # 字体
        fams = set(tkfont.families(self))
        for cand in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI"):
            if cand in fams:
                self.FONT = cand
                break
        else:
            self.FONT = "Segoe UI"
        for cand in ("Cascadia Mono", "Consolas", "Courier New"):
            if cand in fams:
                self.MONO = cand
                break
        else:
            self.MONO = "Courier New"
        self.f_title = tkfont.Font(family=self.FONT, size=10, weight="bold")
        self.f_label = tkfont.Font(family=self.FONT, size=10)
        self.f_small = tkfont.Font(family=self.FONT, size=9)

        self.settings = self._load_settings()
        self.tasks = []
        self.rows = {}
        self.waiting = []
        self.q = queue.Queue()
        self._tid = 0
        self._ytdlp_cmd = None
        self._ytdlp_ver = None
        self._js_runtimes = find_js_runtimes()
        self._qjs_ver = None
        self._ffmpeg = None
        self._ffmpeg_ver = None
        self._asked_ffmpeg = False
        self._busy_download = False
        self._closing = False
        self._tools_ready = False
        self._pending_start = False
        self._installing = None
        self._install_queue = []
        self._install_kind_auto = True
        self._auto_tried = set()
        self._update_checked = set()
        self._tools_ui = None
        self._tool_notices = {}
        self._tool_notice_custom = set()
        self._bar_hide_job = None
        self.log_win = None
        self.adv_win = None
        self.log_open = False
        self.adv_open = False
        self._log_visible = False
        self._adv_visible = False
        self._log_placed = False
        self._adv_placed = False
        self._log_pending = []
        self.offline = "--offline" in sys.argv
        self.smoke = any(a.startswith("--smoke") for a in sys.argv[1:])
        self._autostart = ""
        for a in sys.argv[1:]:
            if a.startswith("--autostart="):
                self._autostart = a.split("=", 1)[1].strip()

        self._setup_style()
        self._build_ui()
        self._apply_settings()
        self._center()
        # 还在隐藏状态时就把标题栏设成深色、把窗口类背景刷成深色，
        # 这样窗口第一次出现就是深色界面，不会先闪一下白色标题栏 / 白底
        self._paint_window_bg_dark(self)
        self._set_dark_titlebar()
        self.deiconify()
        self._set_dark_titlebar()
        self.after(60, self._center)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(80, self._pump)
        self.bind("<Control-Return>", lambda e: self.start_downloads())
        self.bind("<Control-v>", self._global_paste)
        threading.Thread(target=self._detect_tools, daemon=True).start()
        if "--demo" in sys.argv:
            self.after(400, self._inject_demo)
        if "--metrics" in sys.argv:
            self.after(1200, self._dump_metrics)

    def _demo_install_bar(self):
        """开发期截图用：伪造一条安装进度。"""
        self._show_inst_bar("正在下载并安装最新版 ffmpeg …")
        self._inst_progress(38.0, 42 * 1048576, 110 * 1048576, 2.6 * 1048576)

    def _dump_metrics(self):
        """开发期排版自检：python ytdlp_gui.py --metrics（窗口版也会写入 metrics.txt）"""
        self._metric_lines = ["scale %.3f window %dx%d screen %dx%d dpi %s" % (
            self.S, self.winfo_width(), self.winfo_height(),
            self.winfo_screenwidth(), self.winfo_screenheight(),
            self.tk.call("tk", "scaling"))]
        print(self._metric_lines[0])
        for name in ("body", "queue_card", "txt_url", "q_canvas"):
            w = getattr(self, name, None)
            if w is not None:
                print("%-11s h=%s mapped=%s" % (name, w.winfo_height(), w.winfo_ismapped()))
        print("log_visible=%s adv_visible=%s" % (
            getattr(self, "_log_visible", False), getattr(self, "_adv_visible", False)))
        if getattr(self, "log_win", None) is not None and self._log_visible:
            print("log_win     %dx%d" % (self.log_win.winfo_width(),
                                         self.log_win.winfo_height()))
        if getattr(self, "adv_win", None) is not None and self._adv_visible:
            print("adv_win     %dx%d" % (self.adv_win.winfo_width(),
                                         self.adv_win.winfo_height()))
        for child in self.body.winfo_children():
            self._metric_lines.append("  card y=%-4s h=%-4s" %
                                      (child.winfo_y(), child.winfo_height()))
        try:
            with open(os.path.join(APP_DIR, "metrics.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(self._metric_lines))
        except Exception:
            pass

    def _inject_demo(self):
        """开发期用的假数据，便于检查界面排版"""
        demo = [
            ("https://www.youtube.com/watch?v=dQw4w9WgXcQ",
             "Rick Astley - Never Gonna Give You Up (Official Video) 4K Remaster",
             "running", 43.6, "5.2MiB/s", "00:18", "1.2GiB"),
            ("https://www.bilibili.com/video/BV1xx411c7mD",
             "【4K 60帧】城市夜景航拍合集 · 第 12 集", "post", 100.0, "", "", "480MiB"),
            ("https://www.bilibili.com/video/BV1Ab4y1c7xY",
             "Podcast 第 38 期：聊聊独立开发", "done", 100.0, "", "", "62MiB"),
            ("https://vimeo.com/123456789", "https://vimeo.com/123456789",
             "error", 12.0, "", "", ""),
        ]
        try:
            self.attributes("-topmost", True)
            self.lift()
        except Exception:
            pass
        if "--demolog" in sys.argv:
            self._show_log_window()
        if "--demoadv" in sys.argv:
            self._show_adv_window()
        if "--demoinst" in sys.argv:
            self.after(400, self._demo_install_bar)
        if "--demotools" in sys.argv:
            self.after(600, self._open_tools)
        for url, title, state, pct, spd, eta, total in demo:
            self._tid += 1
            t = Task(self._tid, url, dict(self._snapshot()))
            t.title = title
            t.state = state
            self.tasks.append(t)
            row = TaskRow(self.q_inner, self, t)
            row.pack(fill="x", pady=(0, self.px(8)))
            self.rows[t.tid] = row
            row.set_title(title, "youtube  ·  3:33  ·  ≤1080p")
            if pct:
                row.set_progress(pct, spd, eta, total)
            row.set_state(state)
            if state == "error":
                row.set_meta("无法解析该链接 · 点击右侧按钮打开目录")
        self._sync_empty_hint()
        self._update_count()
        for lvl, msg in (("cmd", "$ yt-dlp --newline -f bv*+ba/b https://youtu.be/xxx"),
                         ("info", "[youtube] Extracting URL: https://youtu.be/xxx"),
                         ("ok", "yt-dlp：C:\\Users\\me\\Downloads\\yt-dlp.exe"),
                         ("warn", "ffmpeg：未找到"),
                         ("info", "[download] Destination: 视频标题.mp4"),
                         ("err", "ERROR: 该视频需要登录，请设置 Cookies 来源")):
            self._log(msg, lvl, raw=True)

    # ---------------- 主题 / 字体
    def px(self, v):
        return int(round(v * self.S))

    def truncate(self, font, text, maxw):
        if not text:
            return ""
        if font.measure(text) <= maxw:
            return text
        cut = text
        while cut and font.measure(cut + "…") > maxw:
            cut = cut[:-1]
        return (cut + "…") if cut else "…"

    def _setup_style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure("Dark.Vertical.TScrollbar", gripcount=0, background=T["border_hi"],
                     darkcolor=T["panel"], lightcolor=T["panel"],
                     troughcolor=T["panel"], bordercolor=T["panel"],
                     arrowcolor=T["panel"], relief="flat", borderwidth=0,
                     arrowsize=self.px(8), width=self.px(9))
        st.map("Dark.Vertical.TScrollbar", background=[("active", T["border_hi"])])
        st.configure("Dark.TCombobox", fieldbackground=T["panel_hi"], background=T["panel_hi"],
                     foreground=T["text"], arrowcolor=T["sub"], bordercolor=T["border"],
                     lightcolor=T["border"], darkcolor=T["border"], relief="flat",
                     padding=(self.px(8), self.px(4)))
        st.map("Dark.TCombobox",
               fieldbackground=[("readonly", T["panel_hi"])],
               foreground=[("readonly", T["text"])],
               background=[("readonly", T["panel_hi"])],
               bordercolor=[("focus", T["accent_hi"])],
               arrowcolor=[("active", T["text"])])
        self.option_add("*TCombobox*Listbox.background", T["panel_hi"])
        self.option_add("*TCombobox*Listbox.foreground", T["text"])
        self.option_add("*TCombobox*Listbox.selectBackground", T["accent"])
        self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.option_add("*TCombobox*Listbox.font", (self.FONT, 10))

    # ---------------- 设置持久化
    def _load_settings(self):
        s = dict(DEFAULT_SETTINGS)
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
                s.update(json.load(f))
        except Exception:
            pass
        if not s.get("out_dir"):
            s["out_dir"] = default_out_dir()
        return s

    def _save_settings(self):
        try:
            merged = dict(self.settings)
            merged.update(self._snapshot())
            self.settings = merged
            with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _snapshot(self):
        return {
            "out_dir": self.var_dir.get().strip() or default_out_dir(),
            "mode": self.seg_mode.value,
            "audio_fmt": self.var_audio.get(),
            "template": self.var_template.get().strip() or "%(title)s.%(ext)s",
            "subs": bool(self.var_subs.get()),
            "thumb": bool(self.var_thumb.get()),
            "meta": bool(self.var_meta.get()),
            "sponsor": bool(self.var_sponsor.get()),
            "playlist": False,
            "win_names": bool(self.var_winnames.get()),
            "cookies": self.var_cookies.get(),
            "cookie_file": self.var_cookie_file.get().strip(),
            "proxy": self.var_proxy.get().strip(),
            "rate": self.var_rate.get().strip(),
            "frags": self.var_frags.get(),
            "parallel": "1",
            "adv_open": bool(self.adv_open),
            "log_open": bool(self.log_open),
        }

    def _apply_settings(self):
        s = self.settings
        self.var_dir.set(s["out_dir"])
        self.seg_mode.set_value(s["mode"])
        self.var_audio.set(s["audio_fmt"])
        self.var_template.set(s["template"])
        self.var_subs.set(s["subs"])
        self.var_thumb.set(s["thumb"])
        self.var_meta.set(s["meta"])
        self.var_sponsor.set(s["sponsor"])
        self.var_playlist.set(s["playlist"])
        self.var_winnames.set(s["win_names"])
        self.var_cookies.set(s["cookies"])
        self.var_cookie_file.set(s.get("cookie_file", ""))
        self.var_proxy.set(s["proxy"])
        self.var_rate.set(s["rate"])
        self.var_frags.set(s["frags"])
        self.var_parallel.set(s["parallel"])
        self._on_mode(s["mode"])
        # 日志 / 高级选项改为独立弹窗，启动时不主动弹出，避免遮挡主界面
        self.log_open = False
        self.adv_open = False

    # ---------------- 界面
    def _build_ui(self):
        self._build_header()
        self._build_install_bar()
        self._build_statusbar()

        body = tk.Frame(self, bg=T["bg"])
        body.pack(fill="both", expand=True, padx=self.px(20), pady=(0, self.px(4)))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(2, weight=1, minsize=self.px(260))
        self.body = body
        self._build_url_card(body)
        self._build_settings_card(body)
        # 下载队列独占剩余全部高度；日志 / 高级选项改为独立弹窗，不再挤压队列
        self._build_queue_card(body)
        self._build_log_window()
        self._build_adv_window()

    def _build_install_bar(self):
        """依赖下载 / 更新进度条（默认隐藏）。"""
        bar = tk.Frame(self, bg=T["panel_hi"], highlightbackground=T["border_hi"],
                       highlightthickness=1)
        self.inst_bar = bar
        inner = tk.Frame(bar, bg=T["panel_hi"])
        inner.pack(fill="x", padx=self.px(14), pady=self.px(10))

        self.inst_dot = tk.Canvas(inner, width=self.px(8), height=self.px(8),
                                  bg=T["panel_hi"], highlightthickness=0)
        self.inst_dot.pack(side="left", padx=(0, self.px(9)))
        self.lbl_inst = tk.Label(inner, text="", bg=T["panel_hi"], fg=T["text"],
                                 font=(self.FONT, 10, "bold"), anchor="w")
        self.lbl_inst.pack(side="left")

        self.lbl_inst_pct = tk.Label(inner, text="", bg=T["panel_hi"], fg=T["sub"],
                                     font=(self.MONO, 9), anchor="e")
        self.lbl_inst_pct.pack(side="right", padx=(self.px(12), 0))
        self.pb_inst = tk.Canvas(inner, height=self.px(6), bg=T["panel_hi"],
                                 highlightthickness=0, width=self.px(160))
        self.pb_inst.pack(side="left", fill="x", expand=True,
                          padx=(self.px(16), 0), pady=self.px(5))
        self.pb_inst.bind("<Configure>", lambda e: self._draw_inst_bar(self._inst_pct))
        self._inst_pct = 0.0
        self._inst_color = T["accent"]

    def _draw_inst_bar(self, pct):
        c = self.pb_inst
        c.delete("all")
        w = max(c.winfo_width(), self.px(120))
        h = self.px(6)
        r = h / 2.0
        rr(c, 0, 0, w - 1, h - 1, r, fill=T["track"], outline="")
        if pct > 0:
            rr(c, 0, 0, max(h, (w - 1) * min(pct, 100.0) / 100.0), h - 1, r,
               fill=self._inst_color, outline="")

    def _inst_dot_color(self, color):
        c = self.inst_dot
        c.delete("all")
        c.create_oval(0, 0, self.px(8) - 1, self.px(8) - 1, fill=color, outline="")

    def _show_inst_bar(self, text, color=None):
        if self._bar_hide_job is not None:
            try:
                self.after_cancel(self._bar_hide_job)
            except Exception:
                pass
            self._bar_hide_job = None
        self._inst_color = color or T["accent"]
        self._inst_pct = 0.0
        self._inst_dot_color(self._inst_color)
        self.lbl_inst.configure(text=text, fg=T["text"])
        self.lbl_inst_pct.configure(text="", fg=T["sub"])
        self._draw_inst_bar(0)
        if not self.inst_bar.winfo_manager():
            self.inst_bar.pack(fill="x", padx=self.px(20), pady=(0, self.px(10)),
                               before=self.body)

    def _set_inst_text(self, text):
        self.lbl_inst.configure(text=text)

    def _inst_progress(self, pct, got, total, speed):
        if self._installing:
            name = "yt-dlp" if self._installing == "ytdlp" else "ffmpeg"
            want = "正在下载最新版 %s …" % name
            if self.lbl_inst.cget("text") != want:
                self.lbl_inst.configure(text=want)
        self._inst_pct = pct
        self._draw_inst_bar(pct)
        bits = []
        if total:
            bits.append("%.0f%%" % pct)
            bits.append("%s / %s" % (human_size(got), human_size(total)))
        else:
            bits.append(human_size(got))
        if speed:
            bits.append("%s/s" % human_size(speed))
        self.lbl_inst_pct.configure(text="   ".join(bits), fg=T["sub"])

    def _finish_inst_bar(self, ok, text, hide_after=None, popup=None):
        self._inst_color = T["ok"] if ok else T["err"]
        self._inst_dot_color(self._inst_color)
        self.lbl_inst.configure(text=text, fg=T["ok"] if ok else T["err"])
        self._inst_pct = 100.0 if ok else self._inst_pct
        self._draw_inst_bar(self._inst_pct)
        if ok:
            self.lbl_inst_pct.configure(text="已完成", fg=T["ok"])
            self._beep()
        else:
            self.lbl_inst_pct.configure(text="安装失败", fg=T["err"])
        if popup:
            messagebox.showinfo("完成", popup, parent=self)
        if hide_after:
            self._bar_hide_job = self.after(hide_after, self._hide_inst_bar)

    def _hide_inst_bar(self):
        self._bar_hide_job = None
        if self.inst_bar.winfo_manager():
            self.inst_bar.pack_forget()

    def _build_header(self):
        head = tk.Frame(self, bg=T["bg"])
        head.pack(fill="x", padx=self.px(20), pady=(self.px(15), self.px(11)))

        logo = tk.Canvas(head, width=self.px(36), height=self.px(36), bg=T["bg"],
                         highlightthickness=0)
        logo.pack(side="left")
        s = self.px(36)
        rr(logo, 0, 0, s, s, self.px(10), fill=T["accent"], outline="")
        # 与软件图标一致：只保留居中的白色播放三角
        logo.create_polygon([s * 0.38, s * 0.25, s * 0.38, s * 0.75, s * 0.73, s * 0.50],
                            fill="#ffffff", outline="")

        tbox = tk.Frame(head, bg=T["bg"])
        tbox.pack(side="left", padx=(self.px(11), 0))
        tk.Label(tbox, text=APP_NAME, bg=T["bg"], fg=T["text"],
                 font=(self.FONT, 16, "bold")).pack(anchor="w")
        tk.Label(tbox, text="v%s  ·  Windows 图形化下载器 · Powered by yt-dlp" % APP_VER,
                 bg=T["bg"], fg=T["muted"], font=(self.FONT, 9)).pack(anchor="w")

        self.chip_ff = Chip(head, "ffmpeg 检测中", self, command=self._open_tools)
        self.chip_ff.pack(side="right", padx=(self.px(7), 0))
        self.chip_yt = Chip(head, "yt-dlp 检测中", self, command=self._open_tools)
        self.chip_yt.pack(side="right", padx=(self.px(7), 0))

        tk.Frame(self, bg=T["border"], height=1).pack(fill="x", padx=self.px(20))

    def _section_title(self, parent, text, sub=None):
        row = tk.Frame(parent, bg=T["panel"])
        bar = tk.Frame(row, bg=T["accent"], width=self.px(3), height=self.px(13))
        bar.pack(side="left", padx=(0, self.px(8)))
        tk.Label(row, text=text, bg=T["panel"], fg=T["text"],
                 font=(self.FONT, 10, "bold")).pack(side="left")
        if sub:
            tk.Label(row, text=sub, bg=T["panel"], fg=T["muted"],
                     font=(self.FONT, 9)).pack(side="left", padx=(self.px(8), 0))
        return row

    def _entry(self, parent, var, width=20):
        e = tk.Entry(parent, textvariable=var, bg=T["panel_hi"], fg=T["text"],
                     insertbackground=T["accent"], relief="flat", bd=0,
                     highlightthickness=1, highlightbackground=T["border_hi"],
                     highlightcolor=T["accent_hi"], font=(self.FONT, 10), width=width)
        return e

    def _combo(self, parent, var, values, width=10):
        c = ttk.Combobox(parent, textvariable=var, values=values, width=width,
                         state="readonly", style="Dark.TCombobox", font=(self.FONT, 10))
        return c

    def _check(self, parent, text, var):
        return tk.Checkbutton(parent, text=text, variable=var, bg=T["panel"],
                              fg=T["label"], activebackground=T["panel"],
                              activeforeground=T["text"], selectcolor=T["panel_hi2"],
                              font=(self.FONT, 10), bd=0, highlightthickness=0,
                              anchor="w", cursor="hand2",
                              padx=0, pady=0)

    def _build_url_card(self, parent):
        card = Card(parent, self)
        card.grid(row=0, column=0, sticky="ew", pady=(0, self.px(9)))
        pad = self.px(14)

        self._section_title(card, "视频链接",
                            "粘贴分享文案或链接即可，自动识别其中的网址 · 一次只下载一个视频"
                            ).pack(fill="x", padx=pad, pady=(self.px(12), self.px(8)))

        mid = tk.Frame(card, bg=T["panel"])
        mid.pack(fill="x", padx=pad, pady=(0, self.px(12)))

        box = tk.Frame(mid, bg=T["panel_hi"], highlightbackground=T["border"],
                       highlightthickness=1, height=self.px(80))
        box.pack(side="left", fill="both", expand=True)
        box.pack_propagate(False)
        self.txt_url = tk.Text(box, height=1, bg=T["panel_hi"], fg=T["text"],
                               insertbackground=T["accent_hi"], relief="flat", bd=0,
                               highlightthickness=0, font=(self.FONT, 11), wrap="none",
                               padx=self.px(12), pady=self.px(24))
        self.txt_url.pack(fill="both", expand=True)
        # 占位提示用独立的 Label 叠在输入框上，绝不写进 Text 内容：
        # 这样无论什么时候粘贴、用什么方式粘贴，都不会把提示文字一起带进去。
        self._ph = "粘贴分享文案或链接，自动识别网址…"
        self._ph_on = False
        self.lbl_ph = tk.Label(box, text=self._ph, bg=T["panel_hi"], fg=T["muted"],
                               font=(self.FONT, 11), anchor="w", cursor="xterm")
        self.lbl_ph.bind("<Button-1>", self._focus_url_from_placeholder)
        self.txt_url.bind("<<Modified>>", self._on_url_modified)
        self.txt_url.bind("<<Paste>>", self._on_url_paste)
        self.txt_url.bind("<FocusIn>", self._maybe_placeholder)
        self.txt_url.bind("<FocusOut>", self._on_url_focus_out)
        self.txt_url.bind("<Return>", self._on_url_return)
        self.txt_url.bind("<KeyRelease>", self._maybe_placeholder)
        self._sync_placeholder()

        side = tk.Frame(mid, bg=T["panel"])
        side.pack(side="left", fill="y", padx=(self.px(10), 0))
        self.btn_start = RButton(side, "开始下载", command=self.start_downloads, app=self,
                                 width=self.px(150), height=self.px(44),
                                 font=(self.FONT, 11, "bold"), style="solid")
        self.btn_start.pack(fill="x")
        srow = tk.Frame(side, bg=T["panel"])
        srow.pack(fill="x", pady=(self.px(7), 0))
        RButton(srow, "粘贴", command=self._paste, app=self, width=self.px(71),
                height=self.px(29), radius=8, style="ghost").pack(side="left")
        RButton(srow, "清空", command=self._clear_urls, app=self, width=self.px(71),
                height=self.px(29), radius=8, style="ghost").pack(side="left",
                                                                  padx=(self.px(7), 0))

    def _sync_placeholder(self):
        """按输入框实际内容显示/隐藏叠加的占位提示（不修改 Text 内容）。"""
        try:
            raw = self.txt_url.get("1.0", "end").strip()
        except Exception:
            raw = ""
        try:
            focused = self.focus_get() is self.txt_url
        except Exception:
            focused = False
        show = (not raw) and not focused
        if show:
            if not self._ph_on or not self.lbl_ph.winfo_manager():
                self.lbl_ph.place(x=self.px(13), y=self.px(25))
                self.lbl_ph.lift()
            self._ph_on = True
        else:
            if self._ph_on or self.lbl_ph.winfo_manager():
                self.lbl_ph.place_forget()
            self._ph_on = False

    def _show_placeholder(self):
        self._sync_placeholder()

    def _hide_placeholder(self, _e=None):
        self._sync_placeholder()

    def _maybe_placeholder(self, _e=None):
        self._sync_placeholder()

    def _on_url_modified(self, _e=None):
        try:
            self.txt_url.edit_modified(False)
        except Exception:
            pass
        self._sync_placeholder()

    def _focus_url_from_placeholder(self, _e=None):
        self.txt_url.focus_set()
        self._sync_placeholder()
        return "break"

    def _set_url_text(self, value):
        self.txt_url.delete("1.0", "end")
        if value:
            self.txt_url.insert("1.0", value)
        try:
            self.txt_url.edit_modified(False)
        except Exception:
            pass
        self._ph_on = False
        self._sync_placeholder()

    def _normalize_url_field(self, quiet=False):
        """把输入框里的分享文案自动整理成纯网址（保留第一个链接）。"""
        raw = self.txt_url.get("1.0", "end").strip()
        if not raw:
            self._sync_placeholder()
            return ""
        urls = extract_urls(raw)
        if not urls:
            return ""
        url = urls[0]
        if url != raw:
            self._set_url_text(url)
            self.txt_url.see("end")
            if not quiet:
                extra = "" if len(urls) == 1 else "（检测到 %d 个链接，只取第一个）" % len(urls)
                self._log("已自动识别链接：%s %s" % (url, extra), "ok")
        return url

    def _on_url_focus_out(self, _e=None):
        self._normalize_url_field()
        self._sync_placeholder()

    def _on_url_return(self, _e=None):
        self.start_downloads()
        return "break"

    def _on_url_paste(self, _e=None):
        # 控件绑定先于默认粘贴执行，稍等默认粘贴完成后再提取网址
        self.after(30, self._normalize_after_paste)

    def _normalize_after_paste(self):
        self._normalize_url_field()
        self._sync_placeholder()

    def _build_settings_card(self, parent):
        card = Card(parent, self)
        card.grid(row=1, column=0, sticky="ew", pady=(0, self.px(9)))
        pad = self.px(15)

        grid = tk.Frame(card, bg=T["panel"])
        grid.pack(fill="x", padx=pad, pady=(self.px(12), self.px(12)))
        grid.grid_columnconfigure(1, weight=1)

        tk.Label(grid, text="保存目录", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 10), width=7, anchor="w"
                 ).grid(row=0, column=0, sticky="w", padx=(0, self.px(12)),
                        pady=(0, self.px(12)))
        dir_row = tk.Frame(grid, bg=T["panel"])
        dir_row.grid(row=0, column=1, sticky="ew", pady=(0, self.px(12)))
        self.var_dir = tk.StringVar()
        self._entry(dir_row, self.var_dir).pack(side="left", fill="x", expand=True,
                                                ipady=self.px(5))
        RButton(dir_row, "浏览", command=self._choose_dir, app=self, height=self.px(30),
                radius=8, style="ghost", pad=self.px(14)).pack(side="left",
                                                               padx=(self.px(8), 0))
        RButton(dir_row, "打开", command=self._open_outdir, app=self, height=self.px(30),
                radius=8, style="ghost", pad=self.px(14)).pack(side="left",
                                                               padx=(self.px(6), 0))

        tk.Label(grid, text="下载模式", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 10), width=7, anchor="w"
                 ).grid(row=1, column=0, sticky="w", padx=(0, self.px(12)))
        mode_row = tk.Frame(grid, bg=T["panel"])
        mode_row.grid(row=1, column=1, sticky="ew")
        self.seg_mode = Segmented(mode_row, MODE_CHOICES, self.settings["mode"],
                                  command=self._on_mode, app=self)
        self.seg_mode.pack(side="left")

        self.audio_box = tk.Frame(mode_row, bg=T["panel"])
        tk.Label(self.audio_box, text="音频格式", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 10)).pack(side="left", padx=(self.px(18), self.px(7)))
        self.var_audio = tk.StringVar(value=self.settings["audio_fmt"])
        self._combo(self.audio_box, self.var_audio, AUDIO_CHOICES, width=7
                    ).pack(side="left")

    def _build_adv_window(self):
        """高级选项放在独立弹窗里：展开时不会挤压下载队列。"""
        win = tk.Toplevel(self)
        win.withdraw()
        win.title("高级选项 — %s" % APP_NAME)
        win.configure(bg=T["bg"])
        win.transient(self)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self._hide_adv_window)
        win.bind("<Escape>", lambda e: self._hide_adv_window())
        self.adv_win = win

        outer = tk.Frame(win, bg=T["bg"])
        outer.pack(fill="both", expand=True, padx=self.px(12), pady=self.px(12))
        card = Card(outer, self)
        card.pack(fill="both", expand=True)
        self.adv_card = card
        pad = self.px(14)

        hd = tk.Frame(card, bg=T["panel"])
        hd.pack(fill="x", padx=pad, pady=(self.px(12), self.px(9)))
        self._section_title(hd, "高级选项", "字幕 · 封面 · 元数据 · Cookies · 代理 · 限速"
                            ).pack(side="left")
        RButton(hd, "关闭", command=self._hide_adv_window, app=self, height=self.px(26),
                radius=7, style="ghost", pad=self.px(10),
                font=(self.FONT, 9)).pack(side="right")
        tk.Frame(card, bg=T["border"], height=1).pack(fill="x", padx=pad,
                                                       pady=(0, self.px(10)))

        grid = tk.Frame(card, bg=T["panel"])
        grid.pack(fill="x", padx=pad, pady=(0, pad))
        grid.grid_columnconfigure(3, weight=1)
        col_a = tk.Frame(grid, bg=T["panel"])
        col_a.grid(row=0, column=0, sticky="nw", padx=(0, self.px(12)))
        col_b = tk.Frame(grid, bg=T["panel"])
        col_b.grid(row=0, column=1, sticky="nw", padx=(0, self.px(26)))
        tk.Frame(grid, bg=T["border"], width=1).grid(
            row=0, column=2, sticky="ns", padx=(0, self.px(16)), pady=self.px(2))
        right = tk.Frame(grid, bg=T["panel"])
        right.grid(row=0, column=3, sticky="new")

        self.var_subs = tk.BooleanVar()
        self.var_thumb = tk.BooleanVar()
        self.var_meta = tk.BooleanVar()
        self.var_sponsor = tk.BooleanVar()
        self.var_playlist = tk.BooleanVar()
        self.var_winnames = tk.BooleanVar()
        left_items = (("下载并嵌入字幕", self.var_subs),
                      ("嵌入视频封面图", self.var_thumb),
                      ("写入元数据", self.var_meta))
        right_items = (("移除赞助片段", self.var_sponsor),
                       ("Windows 兼容文件名", self.var_winnames))
        for text, var in left_items:
            self._check(col_a, text, var).pack(fill="x")
        for text, var in right_items:
            self._check(col_b, text, var).pack(fill="x")

        g = tk.Frame(right, bg=T["panel"])
        g.pack(fill="x")
        g.grid_columnconfigure(1, weight=1)

        def row(idx, label, widget):
            tk.Label(g, text=label, bg=T["panel"], fg=T["sub"], font=(self.FONT, 9),
                     anchor="w").grid(row=idx, column=0, sticky="w",
                                      padx=(0, self.px(8)), pady=self.px(2))
            widget.grid(row=idx, column=1, sticky="ew", pady=self.px(2), ipady=self.px(2))

        self.var_template = tk.StringVar()
        self.var_cookies = tk.StringVar()
        self.var_cookie_file = tk.StringVar()
        self.var_proxy = tk.StringVar()
        self.var_rate = tk.StringVar()
        self.var_frags = tk.StringVar()
        self.var_parallel = tk.StringVar()

        row(0, "文件名模板", self._entry(g, self.var_template, width=18))
        row(1, "Cookies 来源", self._combo(g, self.var_cookies, COOKIE_CHOICES, width=16))
        cf = tk.Frame(g, bg=T["panel"])
        self._entry(cf, self.var_cookie_file, width=10).pack(
            side="left", fill="x", expand=True, ipady=self.px(2))
        RButton(cf, "浏览…", command=self._pick_cookie_file, app=self, height=self.px(26),
                radius=7, style="ghost", surface=T["panel_hi"], pad=self.px(8),
                font=(self.FONT, 9)).pack(side="left", padx=(self.px(6), 0))
        row(2, "Cookies 文件", cf)
        row(3, "代理服务器", self._entry(g, self.var_proxy, width=18))
        tk.Label(g, text="限速", bg=T["panel"], fg=T["sub"], font=(self.FONT, 9),
                 anchor="w").grid(row=4, column=0, sticky="w", padx=(0, self.px(8)),
                                  pady=self.px(2))
        r3 = tk.Frame(g, bg=T["panel"])
        r3.grid(row=4, column=1, sticky="ew", pady=self.px(2))
        self._entry(r3, self.var_rate, width=7).pack(side="left", ipady=self.px(2))
        tk.Label(r3, text="分片", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 9)).pack(side="left", padx=(self.px(14), self.px(5)))
        self._combo(r3, self.var_frags, [str(i) for i in range(1, 9)], width=3
                    ).pack(side="left")

        tk.Label(right, text="代理留空则直连；限速例如 5M 或 800K\n"
                             "「Cookies 来源」：选哪个浏览器，下载失败后\n"
                             "就从哪个浏览器读取该链接网站的 Cookie，\n"
                             "按网站分别存为 cookies_<域名>.txt 后自动重试\n"
                             "（若已选「Cookies 文件」则优先用该文件）",
                 bg=T["panel"], fg=T["muted"], font=(self.FONT, 9), justify="left",
                 anchor="w", wraplength=self.px(330)).pack(fill="x", pady=(self.px(6), 0))

    def _pick_cookie_file(self):
        path = filedialog.askopenfilename(
            parent=self, title="选择 cookies.txt",
            filetypes=[("Cookies 文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        self.var_cookie_file.set(path)
        self.var_cookies.set("无")
        self._log("已选择 Cookies 文件：%s（将优先用该文件）" % path, "ok")

    def _build_queue_card(self, parent):
        card = Card(parent, self)
        card.grid(row=2, column=0, sticky="nsew")
        self.queue_card = card
        pad = self.px(14)

        hd = tk.Frame(card, bg=T["panel"])
        hd.pack(fill="x", padx=pad, pady=(self.px(11), self.px(8)))
        self._section_title(hd, "下载队列").pack(side="left")
        self.lbl_count = tk.Label(hd, text="0", bg=T["panel"], fg=T["muted"],
                                  font=(self.FONT, 9))
        self.lbl_count.pack(side="left", padx=(self.px(8), 0))
        RButton(hd, "清空已完成", command=self.clear_done, app=self, height=self.px(26),
                radius=7, style="ghost", pad=self.px(10),
                font=(self.FONT, 9)).pack(side="right")
        RButton(hd, "全部取消", command=self.cancel_all, app=self, height=self.px(26),
                radius=7, style="ghost", pad=self.px(10),
                font=(self.FONT, 9)).pack(side="right", padx=(0, self.px(8)))

        wrap = tk.Frame(card, bg=T["panel"])
        wrap.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.q_canvas = tk.Canvas(wrap, bg=T["panel"], highlightthickness=0, bd=0)
        self.q_canvas.grid(row=0, column=0, sticky="nsew")
        self.q_sb = SlimScrollbar(wrap, command=self.q_canvas.yview, app=self,
                                  surface=T["panel"], width=10)
        self.q_sb.grid(row=0, column=1, sticky="ns", padx=(self.px(6), 0))
        self.q_canvas.configure(yscrollcommand=self.q_sb.set)

        self.q_inner = tk.Frame(self.q_canvas, bg=T["panel"])
        self.q_win = self.q_canvas.create_window((0, 0), window=self.q_inner, anchor="nw")
        # 滚动范围按内容实际高度算：内容不满一屏时不允许滚动，滚动条也不显示滑块
        self.q_inner.bind("<Configure>", lambda e: self._sync_queue_scroll())
        self.q_canvas.bind("<Configure>", lambda e: self._sync_queue_scroll())
        self.bind_all("<MouseWheel>", self._on_wheel, add="+")

        self.empty_hint = tk.Frame(self.q_inner, bg=T["panel"])
        tk.Label(self.empty_hint, text="↓", bg=T["panel"], fg=T["border_hi"],
                 font=(self.FONT, 28)).pack(pady=(0, self.px(2)))
        tk.Label(self.empty_hint, text="队列为空", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 11, "bold")).pack()
        tk.Label(self.empty_hint, text="粘贴视频链接后点击「开始下载」",
                 bg=T["panel"], fg=T["muted"], font=(self.FONT, 9)).pack(pady=(self.px(4), 0))
        self._sync_empty_hint()

    def _on_wheel(self, e):
        try:
            w = self.winfo_containing(e.x_root, e.y_root)
        except Exception:
            return
        delta = int(-e.delta / 120) if e.delta else 0
        if not delta:
            return
        # 日志文本框：滚轮只滚日志，不带动队列
        x = w
        while x is not None:
            if x is getattr(self, "txt_log", None) or x is getattr(self, "log_sb", None):
                self.txt_log.yview_scroll(delta, "units")
                return
            x = getattr(x, "master", None)
        # 下载队列：只有内容超出可视区时滚轮才生效
        x = w
        while x is not None:
            if x is self.q_inner or x is self.q_canvas or x is getattr(self, "q_sb", None):
                if self._queue_overflow():
                    self.q_canvas.yview_scroll(delta, "units")
                return
            x = getattr(x, "master", None)

    def _queue_overflow(self):
        try:
            return self.q_inner.winfo_reqheight() > self.q_canvas.winfo_height() + 1
        except Exception:
            return False

    def _sync_queue_scroll(self):
        """内容不满一屏时不产生滚动范围；超出一屏才允许滚动。"""
        try:
            cw = self.q_canvas.winfo_width()
            ch = self.q_canvas.winfo_height()
            content_h = self.q_inner.winfo_reqheight()
            if cw <= 1:
                return
            self.q_canvas.itemconfigure(self.q_win, width=cw)
            if content_h <= ch + 1:
                self.q_canvas.configure(scrollregion=(0, 0, cw, max(ch, 1)))
                self.q_canvas.yview_moveto(0.0)
            else:
                self.q_canvas.configure(scrollregion=(0, 0, cw, content_h))
        except Exception:
            pass

    def _build_log_window(self):
        """运行日志放在独立弹窗里，可拖到主窗口之外单独查看。"""
        win = tk.Toplevel(self)
        win.withdraw()
        win.title("运行日志 — %s" % APP_NAME)
        win.configure(bg=T["bg"])
        win.transient(self)
        win.minsize(self.px(520), self.px(260))
        win.protocol("WM_DELETE_WINDOW", self._hide_log_window)
        win.bind("<Escape>", lambda e: self._hide_log_window())
        win.bind("<MouseWheel>", self._on_log_wheel)
        self.log_win = win
        self._log_w = self.px(780)
        self._log_h = self.px(440)

        outer = tk.Frame(win, bg=T["bg"])
        outer.pack(fill="both", expand=True, padx=self.px(12), pady=self.px(12))
        card = Card(outer, self)
        card.pack(fill="both", expand=True)
        self.log_card = card
        self.log_inner = card
        pad = self.px(14)
        hd = tk.Frame(card, bg=T["panel"])
        hd.pack(fill="x", padx=pad, pady=(self.px(10), self.px(8)))
        tk.Label(hd, text="运行日志", bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 9, "bold")).pack(side="left")
        tk.Label(hd, text="独立窗口，可拖动到主窗口之外", bg=T["panel"], fg=T["muted"],
                 font=(self.FONT, 9)).pack(side="left", padx=(self.px(10), 0))
        RButton(hd, "复制", command=self._copy_log, app=self, height=self.px(22),
                radius=6, style="ghost", pad=self.px(8),
                font=(self.FONT, 8)).pack(side="right")
        RButton(hd, "清空", command=self._clear_log, app=self, height=self.px(22),
                radius=6, style="ghost", pad=self.px(8),
                font=(self.FONT, 8)).pack(side="right", padx=(0, self.px(6)))

        wrap = tk.Frame(card, bg=T["panel"])
        wrap.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        wrap.grid_rowconfigure(0, weight=1)
        wrap.grid_columnconfigure(0, weight=1)
        self.txt_log = tk.Text(wrap, height=6, bg=T["bg"], fg=T["sub"], bd=0,
                               relief="flat", highlightthickness=0,
                               font=(self.MONO, 9), wrap="word",
                               padx=self.px(8), pady=self.px(6))
        self.txt_log.grid(row=0, column=0, sticky="nsew")
        self.log_sb = SlimScrollbar(wrap, command=self.txt_log.yview, app=self,
                                    surface=T["panel"], width=10)
        self.log_sb.grid(row=0, column=1, sticky="ns", padx=(self.px(6), 0))
        self.txt_log.configure(yscrollcommand=self.log_sb.set, state="disabled")
        self.txt_log.tag_config("t", foreground=T["muted"])
        self.txt_log.tag_config("info", foreground=T["sub"])
        self.txt_log.tag_config("ok", foreground=T["ok"])
        self.txt_log.tag_config("warn", foreground=T["warn"])
        self.txt_log.tag_config("err", foreground=T["err"])
        self.txt_log.tag_config("cmd", foreground=T["blue"])
        self.txt_log.bind("<MouseWheel>", self._on_log_wheel)

        # 把弹窗创建之前产生的日志补写进去
        pending, self._log_pending = self._log_pending, []
        for text, level in pending:
            self._append_log(text, level)

    def _on_log_wheel(self, e):
        delta = int(-e.delta / 120) if e.delta else 0
        if delta:
            try:
                self.txt_log.yview_scroll(delta, "units")
            except Exception:
                pass
        return "break"

    def _build_statusbar(self):
        bar = tk.Frame(self, bg=T["bg"])
        bar.pack(fill="x", side="bottom")
        tk.Frame(bar, bg=T["border"], height=1).pack(fill="x")
        inner = tk.Frame(bar, bg=T["bg"])
        inner.pack(fill="x", padx=self.px(18), pady=self.px(7))

        self.pb_total = tk.Canvas(inner, width=self.px(180), height=self.px(6),
                                  bg=T["bg"], highlightthickness=0)
        self.pb_total.pack(side="left")
        self.lbl_total = tk.Label(inner, text="就绪", bg=T["bg"], fg=T["sub"],
                                  font=(self.FONT, 9))
        self.lbl_total.pack(side="left", padx=(self.px(10), 0))

        self.btn_log = RButton(inner, "日志", command=self._toggle_log, app=self,
                               height=self.px(24), radius=7, style="ghost",
                               surface=T["bg"], pad=self.px(10), font=(self.FONT, 9))
        self.btn_log.pack(side="right")
        RButton(inner, "工具", command=self._open_tools, app=self, height=self.px(24),
                radius=7, style="ghost", surface=T["bg"], pad=self.px(10),
                font=(self.FONT, 9)).pack(side="right", padx=(0, self.px(6)))
        self.btn_adv = RButton(inner, "高级选项", command=self._toggle_adv, app=self,
                               height=self.px(24), radius=7, style="ghost",
                               surface=T["bg"], pad=self.px(10), font=(self.FONT, 9))
        self.btn_adv.pack(side="right", padx=(0, self.px(6)))
        self.lbl_speed = tk.Label(inner, text="", bg=T["bg"], fg=T["sub"],
                                  font=(self.FONT, 9))
        self.lbl_speed.pack(side="right", padx=(0, self.px(14)))

    def _work_area(self):
        """任务栏之外的可视区域，避免窗口压到任务栏导致看起来没居中。"""
        if IS_WIN:
            try:
                import ctypes
                from ctypes import wintypes
                r = wintypes.RECT()
                if ctypes.windll.user32.SystemParametersInfoW(
                        0x0030, 0, ctypes.byref(r), 0):
                    return r.left, r.top, r.right - r.left, r.bottom - r.top
            except Exception:
                pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight()

    def _center(self):
        try:
            self.update_idletasks()
        except Exception:
            pass
        ax, ay, aw, ah = self._work_area()
        w = min(self.px(1180), max(self.px(760), aw - self.px(48)))
        h = min(self.px(920), max(self.px(540), ah - self.px(56)))
        self.minsize(self.px(960), self.px(680))

        x = ax + max(0, (aw - w) // 2)
        y = ay + max(0, (ah - h) // 2)
        self.geometry("%dx%d+%d+%d" % (w, h, x, y))
        try:
            # Windows 的边框不对称：量一次客户区偏移后再校正，保证真正居中
            self.update_idletasks()
            dx = self.winfo_rootx() - x
            dy = self.winfo_rooty() - y
            if dx or dy:
                self.geometry("%dx%d+%d+%d" % (w, h, x - dx, y - dy))
        except Exception:
            pass
        try:
            ico = os.path.join(ASSET_DIR, "icon.ico")
            if os.path.exists(ico):
                self.iconbitmap(ico)
        except Exception:
            pass

    def _win_hwnd(self, win):
        """取窗口的顶层 HWND（隐藏状态下也能取到）。"""
        try:
            win.update_idletasks()
        except Exception:
            pass
        try:
            hwnd = int(win.wm_frame(), 16)
            if hwnd:
                return hwnd
        except Exception:
            pass
        try:
            import ctypes
            from ctypes import wintypes
            u = ctypes.windll.user32
            u.GetParent.argtypes = [wintypes.HWND]
            u.GetParent.restype = wintypes.HWND
            return int(u.GetParent(win.winfo_id()) or win.winfo_id())
        except Exception:
            return 0

    def _paint_window_bg_dark(self, win):
        """把 Tk 顶层窗口类的背景刷改成深色，避免首次显示时客户区闪白。"""
        if not IS_WIN:
            return
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = self._win_hwnd(win)
            if not hwnd:
                return
            h = T["bg"].lstrip("#")
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            color = r | (g << 8) | (b << 16)       # COLORREF = 0x00BBGGRR
            gdi = ctypes.windll.gdi32
            u = ctypes.windll.user32
            gdi.CreateSolidBrush.argtypes = [wintypes.DWORD]
            gdi.CreateSolidBrush.restype = wintypes.HANDLE
            u.SetClassLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            u.SetClassLongPtrW.restype = ctypes.c_ssize_t
            brush = gdi.CreateSolidBrush(color)
            if brush:
                u.SetClassLongPtrW(hwnd, -10, brush)   # GCLP_HBRBACKGROUND
        except Exception:
            pass

    def _set_dark_titlebar(self, win=None):
        if not IS_WIN:
            return
        target = win or self
        self._dwmerr = None
        try:
            import ctypes
            from ctypes import wintypes
            hwnd = self._win_hwnd(target)
            if not hwnd:
                return
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                                  ctypes.c_void_p, wintypes.DWORD]
            dwm.DwmSetWindowAttribute.restype = ctypes.c_long
            val = ctypes.c_int(1)
            for attr in (20, 19):
                hr = dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
                self._dwmerr = (attr, hr)
                if hr == 0:
                    break
            # Win11：直接指定标题栏 / 边框颜色（0x00BBGGRR）
            for attr, color in ((35, 0x00221915), (36, 0x00222127), (34, 0x00F5EDE9)):
                c = ctypes.c_int(color)
                dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), ctypes.sizeof(c))
        except Exception as ex:
            self._dwmerr = ("exc", str(ex))

    # ---------------- 独立弹窗：运行日志 / 高级选项
    def _apply_popup_icon(self, win):
        try:
            ico = os.path.join(ASSET_DIR, "icon.ico")
            if os.path.exists(ico):
                win.iconbitmap(ico)
        except Exception:
            pass

    def _place_popup(self, win, w, h, prefer="right"):
        """首次显示时把弹窗摆到主窗口旁边；空间不够就叠在主窗口右下角。"""
        try:
            self.update_idletasks()
        except Exception:
            pass
        ax, ay, aw, ah = self._work_area()
        w = min(w, max(self.px(360), aw - self.px(32)))
        h = min(h, max(self.px(200), ah - self.px(32)))
        mx, my = self.winfo_rootx(), self.winfo_rooty()
        mw, mh = self.winfo_width(), self.winfo_height()
        if mw <= 1 or mh <= 1:
            mx, my, mw, mh = ax, ay, aw, ah
        if prefer == "right":
            if aw - (mx + mw) >= w + self.px(20):
                x, y = mx + mw + self.px(12), my + self.px(36)
            elif mx - ax >= w + self.px(20):
                x, y = mx - w - self.px(12), my + self.px(36)
            else:
                x, y = mx + mw - w - self.px(44), my + mh - h - self.px(64)
        else:
            x = mx + (mw - w) // 2
            y = my + self.px(76)
            if y + h > ay + ah - self.px(16):
                y = max(ay + self.px(16), ay + ah - h - self.px(16))
        x = max(ax + self.px(8), min(x, ax + aw - w - self.px(8)))
        y = max(ay + self.px(8), min(y, ay + ah - h - self.px(8)))
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))

    def _show_log_window(self):
        win = self.log_win
        if win is None:
            return
        if not self._log_placed:
            self._place_popup(win, self._log_w, self._log_h, prefer="right")
            self._log_placed = True
            self._apply_popup_icon(win)
            self._paint_window_bg_dark(win)
            self._set_dark_titlebar(win)
        win.deiconify()
        win.lift()
        self._set_dark_titlebar(win)
        self._log_visible = True
        self.log_open = True
        try:
            self.txt_log.see("end")
        except Exception:
            pass

    def _hide_log_window(self):
        if self.log_win is not None:
            self.log_win.withdraw()
        self._log_visible = False
        self.log_open = False

    def _toggle_log(self):
        if self._log_visible:
            self._hide_log_window()
        else:
            self._show_log_window()

    def _show_adv_window(self):
        win = self.adv_win
        if win is None:
            return
        if not self._adv_placed:
            try:
                win.update_idletasks()
                req_h = win.winfo_reqheight()
                req_w = max(self.px(820), win.winfo_reqwidth())
            except Exception:
                req_h, req_w = self.px(300), self.px(860)
            try:
                parent_w = self.winfo_width()
                if parent_w > 1:
                    req_w = min(req_w, parent_w - self.px(40))
            except Exception:
                pass
            self._place_popup(win, req_w, max(self.px(280), req_h), prefer="center")
            self._adv_placed = True
            self._apply_popup_icon(win)
            self._paint_window_bg_dark(win)
            self._set_dark_titlebar(win)
        win.deiconify()
        win.lift()
        self._set_dark_titlebar(win)
        self._adv_visible = True
        self.adv_open = True
        try:
            win.focus_set()
        except Exception:
            pass

    def _hide_adv_window(self):
        if self.adv_win is not None:
            self.adv_win.withdraw()
        self._adv_visible = False
        self.adv_open = False

    def _toggle_adv(self):
        if self._adv_visible:
            self._hide_adv_window()
        else:
            self._show_adv_window()

    # ---------------- URL 文本
    def _global_paste(self, _e=None):
        """在界面任意位置 Ctrl+V：自动从剪贴板文案里识别网址并填入。"""
        try:
            data = self.clipboard_get()
        except Exception:
            return
        if not data:
            return
        widget = self.focus_get()
        if widget is self.txt_url:
            return
        # 光标在其它输入框里时，让那个输入框正常粘贴，不抢剪贴板
        if isinstance(widget, (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox)):
            return
        if extract_url(data) and not self._collect_url():
            url = extract_url(data)
            self._set_url_text(url)
            self.txt_url.see("end")
            self._log("已自动识别链接：%s" % url, "ok")
            self.txt_url.focus_set()

    def _paste(self):
        try:
            data = self.clipboard_get().strip()
        except Exception:
            return
        if not data:
            return
        url = extract_url(data)
        if not url:
            self._log("剪贴板里没有识别到网址，请复制视频链接或分享文案后再试", "warn")
            return
        self._set_url_text(url)
        self.txt_url.see("end")
        extra = extract_urls(data)
        if len(extra) > 1:
            self._log("检测到 %d 个链接，只保留第一个：%s" % (len(extra), url), "warn")
        self._log("已自动识别链接：%s" % url, "ok")

    def _clear_urls(self):
        self._set_url_text("")
        self.txt_url.focus_set()

    def _collect_url(self):
        raw = self.txt_url.get("1.0", "end")
        return extract_url(raw)

    def _collect_urls(self):
        raw = self.txt_url.get("1.0", "end")
        return extract_urls(raw)

    def _choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.var_dir.get() or default_out_dir(),
                                    title="选择保存目录")
        if d:
            self.var_dir.set(os.path.normpath(d))

    def _open_outdir(self):
        d = self.var_dir.get().strip()
        if not d:
            return
        os.makedirs(d, exist_ok=True)
        open_path(d)

    def _on_mode(self, mode):
        if mode == "audio":
            self.audio_box.pack(side="left")
        else:
            self.audio_box.pack_forget()

    # ---------------- 任务调度
    def start_downloads(self):
        if self._running_count() > 0 or self.waiting:
            self._log("当前已有视频在下载，一次只能下载一个视频，请等待它完成或先取消", "warn")
            if not self.smoke:
                messagebox.showinfo("正在下载中",
                                    "一次只能下载一个视频。\n\n请等待当前任务完成，或点击任务右侧的 ✕ 取消后再试。",
                                    parent=self)
            return
        raw = self.txt_url.get("1.0", "end")
        raw_urls = extract_urls(raw)
        url = raw_urls[0] if raw_urls else ""
        if not url:
            self._sync_placeholder()
            self._log("没有识别到网址，请粘贴视频链接或整段分享文案（会自动提取其中的链接）", "warn")
            self.txt_url.focus_set()
            return
        # 输入框里的分享文案自动替换成识别出的纯链接
        if raw.strip() != url:
            self._set_url_text(url)
            self.txt_url.see("end")
            self._log("已自动识别链接：%s" % url, "ok")
        if len(raw_urls) > 1:
            self._log("检测到 %d 个链接，一次只下载第一个：%s" % (len(raw_urls), url), "warn")
        if not self._ytdlp_cmd:
            if not self._tools_ready or self._installing:
                self._pending_start = True
                self._log("正在准备 yt-dlp，准备完成后会自动开始下载…", "warn")
                return
            self._pending_start = True
            self._start_install("ytdlp", auto=True)
            self._log("yt-dlp 尚未就绪，正在自动安装最新版，完成后开始下载…", "warn")
            return

        out_dir = self.var_dir.get().strip() or default_out_dir()
        if not os.path.isdir(out_dir):
            try:
                os.makedirs(out_dir, exist_ok=True)
            except Exception as ex:
                messagebox.showerror("目录不可用", "无法创建保存目录：\n%s" % ex)
                return

        if not self._ffmpeg and not self._asked_ffmpeg:
            self._asked_ffmpeg = True
            self._log("ffmpeg 尚未就绪，正在后台安装最新版…", "warn")
            self._start_install("ffmpeg", auto=True)

        self._save_settings()
        base = self._snapshot()
        self._tid += 1
        task = Task(self._tid, url, dict(base))
        self.tasks.append(task)
        self.waiting.append(task.tid)
        row = TaskRow(self.q_inner, self, task)
        row.pack(fill="x", pady=(0, self.px(8)))
        self.rows[task.tid] = row
        self._sync_empty_hint()
        # 链接保留在输入框里，方便随时再次下载或核对；不再清空
        self._update_count()
        self._dispatch()
        self.after_idle(self._scroll_queue_bottom)

    def _scroll_queue_bottom(self):
        try:
            self.q_canvas.update_idletasks()
            self._sync_queue_scroll()
            if self._queue_overflow():
                self.q_canvas.yview_moveto(1.0)
        except Exception:
            pass

    def _sync_start_btn(self):
        busy = self._running_count() > 0 or bool(self.waiting)
        if hasattr(self, "btn_start"):
            self.btn_start.set_enabled(not busy)

    def _dispatch(self):
        # 一次只下载一个视频
        parallel = 1
        while self.waiting and self._running_count() < parallel:
            tid = self.waiting.pop(0)
            task = next((t for t in self.tasks if t.tid == tid), None)
            if task is None or task.state != "queued":
                continue
            task.state = "running"
            if task.row:
                task.row.set_state("running", "准备中")
            threading.Thread(target=self._run_task, args=(task,), daemon=True).start()
        self._sync_start_btn()

    def _running_count(self):
        return sum(1 for t in self.tasks if t.state in ("running", "post"))

    def _find_task(self, tid):
        return next((t for t in self.tasks if t.tid == tid), None)

    def _build_cmd(self, task, extra_args=None):
        o = task.opts
        cmd = list(self._ytdlp_cmd)
        if self._ffmpeg:
            cmd += ["--ffmpeg-location", os.path.dirname(self._ffmpeg)]
        # YouTube 的 JS 挑战需要外部运行时（deno / node / quickjs / bun）
        for rt in self._js_runtimes:
            cmd += ["--js-runtimes", rt]
        cmd += [
            "--ignore-config", "--no-color", "--newline",
            "--progress", "--progress-delta", "0.2",
            "--progress-template",
            "download:WB|%(progress.status)s|%(progress._percent_str)s|"
            "%(progress._speed_str)s|%(progress._eta_str)s|"
            "%(progress._total_bytes_estimate_str)s",
            "-P", o["out_dir"],
            "-o", o["template"] or "%(title)s.%(ext)s",
        ]
        if o["win_names"]:
            cmd += ["--windows-filenames"]

        mode = o["mode"]
        if mode == "audio":
            cmd += ["-f", "ba/b", "-x", "--audio-format", o["audio_fmt"],
                    "--audio-quality", "0"]
        else:
            limit = {"best": None, "1080": 1080, "720": 720, "480": 480}.get(mode)
            if self._ffmpeg:
                fmt = "bv*+ba/b" if limit is None else \
                    "bv*[height<=%d]+ba/b[height<=%d]" % (limit, limit)
            else:
                fmt = "b" if limit is None else "b[height<=%d]" % limit
            cmd += ["-f", fmt, "--merge-output-format", "mp4/mkv"]

        if o["playlist"]:
            cmd += ["--yes-playlist", "--ignore-errors"]
        else:
            cmd += ["--no-playlist"]   # 一次只下载一个视频
        if o["subs"]:
            cmd += ["--write-subs", "--write-auto-subs",
                    "--sub-langs", "zh-Hans,zh-CN,zh-TW,zh,en.*"]
            if self._ffmpeg:
                cmd += ["--embed-subs"]
        if o["thumb"]:
            cmd += ["--embed-thumbnail"] if self._ffmpeg else ["--write-thumbnail"]
        if o["meta"]:
            cmd += ["--embed-metadata"]
        if o["sponsor"] and self._ffmpeg:
            cmd += ["--sponsorblock-remove", "sponsor,selfpromo"]
        if o.get("rate"):
            rate = o["rate"]
            if re.fullmatch(r"\d+(\.\d+)?", rate):
                rate += "M"
            cmd += ["--limit-rate", rate]
        if o.get("proxy"):
            cmd += ["--proxy", o["proxy"]]
        cfile = (o.get("cookie_file") or "").strip()
        if cfile and os.path.isfile(cfile):
            cmd += ["--cookies", cfile]
        elif o.get("cookies") and o["cookies"] != "无":
            cmd += ["--cookies-from-browser", o["cookies"]]
        try:
            frags = int(o.get("frags") or 4)
            if frags > 1:
                cmd += ["--concurrent-fragments", str(frags)]
        except Exception:
            pass
        if extra_args:
            cmd += list(extra_args)
        cmd.append(task.url)
        return cmd

    @staticmethod
    def _is_youtube(task):
        d = (task.domain or "").lower()
        return "youtube.com" in d or "youtu.be" in d

    @staticmethod
    def _yt_retryable(task):
        txt = " ".join(task.errors[-3:]).lower()
        # “Sign in to confirm you're not a bot” 是 IP / 身份问题，换客户端也过不去，
        # 直接失败并提示配置 Cookies，避免白等三轮
        if "not a bot" in txt or "sign in to confirm" in txt:
            return False
        return any(k in txt for k in (
            "requested format is not available", "only images are available",
            "no video formats found", "format is not available", "n challenge",
            "nsig", "player response", "player js", "js challenge",
            "unable to extract"))

    # 这些失败与有没有 Cookies 无关，自动获取 Cookies 也解决不了，直接失败
    _NO_COOKIE_HINTS = (
        "未合并", "缺少 ffmpeg", "ffmpeg", "unsupported url", "is not a valid url",
        "video unavailable", "has been removed", "private video", "copyright",
        "http error 404", "no space left", "permission denied", "access is denied",
        "getaddrinfo", "failed to resolve", "name or service not known", "timed out",
        "timeout", "ssl", "connection refused", "connection reset", "connection aborted",
        "network is unreachable", "temporary failure in name resolution",
        "proxyerror", "proxy error", "unable to download webpage", "磁盘空间", "拒绝访问",
    )

    # 出现这些字样说明很可能就是登录态 / 权限问题，优先尝试自动获取 Cookies
    _COOKIE_MAY_HELP_HINTS = (
        "login", "log in", "sign in", "cookie", "not a bot", "403", "401",
        "forbidden", "unauthorized", "requested format", "format is not available",
        "only images", "no video formats", "members", "subscription", "premium",
        "private", "confirm your age", "age-restricted", "age restricted",
        "登录", "会员", "付费", "权限",
    )

    def _should_auto_cookie(self, task, err):
        """下载失败后是否值得自动读取该链接对应网站的 Cookie 再试一次。"""
        if getattr(task, "auto_cookie_tried", False):
            return False
        if task.is_douyin or task.cancel_flag:
            return False
        if not site_key_for_url(task.url):
            return False
        txt = (" ".join(task.errors[-6:]) + " " + (err or "")).lower()
        if any(k in txt for k in self._COOKIE_MAY_HELP_HINTS):
            return True
        return not any(k in txt for k in self._NO_COOKIE_HINTS)

    def _auto_cookie_retry(self, task):
        """下载失败后，按任务链接从浏览器自动导出对应网站的 Cookies，供本任务重新下载。"""
        task.auto_cookie_tried = True
        url = task.url
        site_label = site_label_for_url(url)
        key = site_key_for_url(url)
        self.q.put(("log", ("warn", "下载失败，正在自动获取 %s（%s）的 Cookies 后重试…"
                                    % (site_label, key))))
        self.q.put(("state", (task.tid, "running", "获取 Cookies…")))
        pref = (task.opts.get("cookies") or "").lower()
        browser = None
        if pref not in ("firefox", "opera"):
            browser = pick_cookie_browser(pref)
        if not browser:
            browser = pick_cookie_browser("")
        exe = browser_executable(browser) if browser else None
        prof = browser_profile(browser) if browser else None
        if not browser or not exe or not prof:
            self.q.put(("log", ("warn", "自动获取 Cookies 失败：没有找到可用的 Edge / Chrome 浏览器")))
            return False
        label = _BROWSER_LABELS.get(browser, browser)
        base, prof_name, _db = prof
        was_running = browser_process_running(browser)
        if was_running:
            self.q.put(("log", ("info", "需要临时关闭 %s 读取 Cookies，完成后会自动重新打开并恢复标签页"
                                        % label)))
        try:
            cookies_all = collect_browser_cookies(
                browser, label, exe, base, prof_name, was_running,
                log=lambda msg: self.q.put(("log", ("info", msg))))
        except Exception as ex:
            self.q.put(("log", ("warn", "自动获取 Cookies 失败：%s" % ex)))
            return False
        site_cookies = cookies_for_url(cookies_all, url)
        if not site_cookies:
            self.q.put(("log", ("warn",
                                "自动获取 Cookies 未成功：%s 里没有找到 %s 的 Cookie，"
                                "请确认已在 %s 中打开并登录该网站"
                                % (label, key, label))))
            return False
        path = cookie_file_for_url(url)
        try:
            cnt = write_cookies_txt(site_cookies, path)
        except Exception as ex:
            self.q.put(("log", ("warn", "写入 Cookies 文件失败：%s" % ex)))
            return False
        if cnt <= 0:
            self.q.put(("log", ("warn", "自动获取 Cookies 未成功：没有可用的 %s Cookie" % site_label)))
            return False
        if task.cancel_flag:
            return False
        new_opts = dict(task.opts)
        new_opts["cookie_file"] = path
        task.opts = new_opts
        self.q.put(("log", ("ok", "已从 %s 自动获取 %s 的 %d 个 Cookies，正在重新自动下载…"
                                  % (label, site_label, cnt))))
        return True

    def _run_task(self, task):
        if task.is_douyin:
            self._run_douyin_task(task)
            return
        # 每次任务启动前重新扫描一遍软件目录，刚装好的 QuickJS 立刻生效
        self._js_runtimes = find_js_runtimes()
        o = task.opts
        cfile = (o.get("cookie_file") or "").strip()
        if cfile and not os.path.isfile(cfile):
            self.q.put(("log", ("warn", "提示：Cookies 文件不存在：%s（本次忽略该设置）" % cfile)))
        elif not cfile and o.get("cookies") not in (None, "", "无"):
            if browser_process_running(o["cookies"]):
                self.q.put(("log", ("warn",
                                    "提示：检测到 %s 正在运行，浏览器 Cookie 数据库被占用，"
                                    "读取 Cookies 很可能失败。请完全退出 %s（含托盘图标）后重试，"
                                    "或在「高级选项 → Cookies 文件」选择浏览器导出的 cookies.txt。"
                                    % (o["cookies"], o["cookies"]))))
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        cookie_retried = False
        while True:
            attempts = [[]]
            if self._is_youtube(task):
                if not self._js_runtimes and not cookie_retried:
                    self.q.put(("log", ("warn", "提示：没有检测到 JS 运行时（软件目录 bin\\qjs.exe），"
                                                "YouTube 解析可能失败，请到「工具」安装 QuickJS。")))
                # YouTube 的播放器客户端会不定期失效，默认解析失败时换一组客户端重试
                attempts += [
                    ["--extractor-args", "youtube:player_client=web_embedded,tv,web_safari"],
                    ["--extractor-args", "youtube:player_client=android_vr,ios,mweb,web_embedded"],
                ]
            err = ""
            for idx, extra in enumerate(attempts):
                if task.cancel_flag:
                    self.q.put(("done", (task.tid, None, "已取消")))
                    return
                if idx:
                    task.errors = []
                    self.q.put(("log", ("warn", "YouTube 默认解析失败，正在尝试备用解析通道（%d/%d）…"
                                                % (idx, len(attempts) - 1))))
                    self.q.put(("state", (task.tid, "running", "重试解析…")))
                cmd = self._build_cmd(task, extra)
                self.q.put(("log", ("cmd", "$ " + " ".join(cmd))))
                try:
                    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, env=env,
                                         creationflags=CREATE_NO_WINDOW)
                except Exception as ex:
                    self.q.put(("done", (task.tid, False, "启动失败：%s" % ex)))
                    return
                task.proc = p
                self.q.put(("state", (task.tid, "running", "开始解析…")))
                try:
                    for raw in iter(p.stdout.readline, b""):
                        line = decode_line(raw).rstrip("\r\n")
                        if not line:
                            continue
                        self._handle_line(task, line)
                except Exception:
                    pass
                rc = p.wait()
                task.proc = None
                if task.cancel_flag:
                    self.q.put(("done", (task.tid, None, "已取消")))
                    return
                if rc == 0:
                    msg = "完成"
                    if task.errors:
                        msg = "完成（%d 个错误）" % len(task.errors)
                    self.q.put(("done", (task.tid, True, msg)))
                    return
                if idx < len(attempts) - 1 and self._yt_retryable(task):
                    continue
                err = task.errors[-1] if task.errors else ("yt-dlp 退出码 %d" % rc)
                break
            if not err:
                err = task.errors[-1] if task.errors else "下载失败"
            if not cookie_retried and self._should_auto_cookie(task, err):
                cookie_retried = True
                if self._auto_cookie_retry(task):
                    task.errors = []
                    self.q.put(("progress", (task.tid, 0.0, "", "", "")))
                    self.q.put(("state", (task.tid, "running", "重新下载…")))
                    continue
            self.q.put(("done", (task.tid, False, err)))
            return

    # ---------------- 抖音专用下载：无头浏览器解析 + 直连 CDN
    def _douyin_resolve(self, task):
        """用本机 Edge/Chrome 无头模式打开抖音链接，截获详情接口返回的真实数据。"""
        browser = find_browser()
        if not browser:
            raise RuntimeError("未找到 Edge 或 Chrome 浏览器，无法解析抖音链接")
        port = free_port()
        prof = tempfile.mkdtemp(prefix="ytdlp-studio-edge-")
        args = [browser, "--headless=new", "--disable-gpu", "--mute-audio",
                "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                "--disable-sync", "--hide-scrollbars",
                "--remote-debugging-port=%d" % port, "--user-data-dir=" + prof,
                "--window-size=1400,1000", "about:blank"]
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
        ws = None
        try:
            info = None
            for _ in range(80):
                if task.cancel_flag:
                    raise RuntimeError("已取消")
                time.sleep(0.25)
                try:
                    with urllib.request.urlopen(
                            "http://127.0.0.1:%d/json/version" % port, timeout=2) as r:
                        info = json.loads(r.read().decode("utf-8", "replace"))
                    break
                except Exception:
                    continue
            if not info:
                raise RuntimeError("抖音解析浏览器启动超时")
            targets = json.loads(urllib.request.urlopen(
                "http://127.0.0.1:%d/json" % port, timeout=5).read().decode("utf-8", "replace"))
            page = next((t for t in targets if t.get("type") == "page"), None)
            if not page:
                raise RuntimeError("抖音解析页面未就绪")
            ws = MiniWS(page["webSocketDebuggerUrl"])
            ws.call("Network.enable")
            ws.call("Page.enable")
            ws.call("Page.navigate", {"url": task.url})
            self.q.put(("state", (task.tid, "running", "正在解析抖音视频…")))

            deadline = time.time() + 45
            detail, note = None, None
            while time.time() < deadline:
                if task.cancel_flag:
                    raise RuntimeError("已取消")
                ev = ws.poll_event(0.5)
                if not ev or ev.get("method") != "Network.responseReceived":
                    continue
                resp = ev["params"]["response"]
                if "aweme/detail" not in (resp.get("url") or "") or resp.get("status") != 200:
                    continue
                try:
                    body = ws.call("Network.getResponseBody",
                                   {"requestId": ev["params"]["requestId"]}, timeout=15)
                except Exception:
                    continue
                raw = (body.get("result") or {}).get("body") or ""
                try:
                    data = json.loads(raw)
                except Exception:
                    continue
                if data.get("aweme_detail"):
                    detail = data["aweme_detail"]
                    break
                fd = data.get("filter_detail") or {}
                note = (fd.get("notice") or fd.get("detail_msg") or "").strip() or None
                break
            if not detail:
                raise RuntimeError(note or "解析抖音视频超时，链接可能已失效或作品不可见")

            cookie_header = ""
            try:
                cookies = (ws.call("Storage.getCookies", timeout=10).get("result") or {}).get("cookies", [])
                kv = ["%s=%s" % (c.get("name"), c.get("value")) for c in cookies
                      if "douyin" in (c.get("domain") or "") or "bytedance" in (c.get("domain") or "")]
                cookie_header = "; ".join(kv)
            except Exception:
                pass
            return detail, cookie_header
        finally:
            if ws is not None:
                ws.close()
            try:
                proc.kill()
            except Exception:
                pass
            if IS_WIN:
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                   creationflags=CREATE_NO_WINDOW, timeout=10,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except Exception:
                    pass
            shutil.rmtree(prof, ignore_errors=True)

    def _run_douyin_task(self, task):
        tid = task.tid
        o = task.opts
        self.q.put(("state", (tid, "running", "解析抖音链接…")))
        self.q.put(("log", ("cmd", "$ [抖音专用解析] " + task.url)))
        try:
            detail, cookie_header = self._douyin_resolve(task)
            if task.cancel_flag:
                self.q.put(("done", (tid, None, "已取消")))
                return
            picked = douyin_pick_media(detail, o.get("mode", "best"))
            if not picked:
                raise RuntimeError("没有从抖音详情里找到可用的视频地址")
            media_url, title, author, height = picked
            aweme_id = str(detail.get("aweme_id") or "")
            desc = title or "抖音视频"
            name = safe_filename(desc)
            out_dir = o.get("out_dir") or default_out_dir()
            os.makedirs(out_dir, exist_ok=True)

            tmpl = o.get("template") or "%(title)s.%(ext)s"
            fname = (tmpl.replace("%(title)s", name).replace("%(id)s", aweme_id)
                     .replace("%(ext)s", "mp4").replace("%(uploader)s", safe_filename(author)))
            fname = safe_filename(os.path.basename(fname), maxlen=120)
            if not fname.lower().endswith(".mp4"):
                fname += ".mp4"
            dest = os.path.join(out_dir, fname)
            task.out_file = dest
            meta = (task.domain or "douyin.com") + " · 抖音"
            if o.get("mode") == "audio":
                meta += " · 音频 → %s" % o.get("audio_fmt", "mp3")
            elif height:
                meta += " · %dp" % height
            self.q.put(("title", (tid, desc, meta)))

            tmp = dest + ".part"
            headers = {"User-Agent": UA_BROWSER, "Referer": "https://www.douyin.com/",
                       "Accept": "*/*"}
            if cookie_header:
                headers["Cookie"] = cookie_header
            req = urllib.request.Request(media_url, headers=headers)
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                got, t0, last = 0, time.time(), 0.0
                while True:
                    if task.cancel_flag:
                        raise RuntimeError("已取消")
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    now = time.time()
                    if now - last > 0.4 or (total and got >= total):
                        dt = max(0.001, now - t0)
                        spd = got / dt
                        pct = (got * 100.0 / total) if total else 0.0
                        eta = ""
                        if total and spd > 0:
                            left = max(0.0, (total - got) / spd)
                            eta = "%02d:%02d" % (int(left) // 60, int(left) % 60)
                        sp_txt = fmt_speed(spd)
                        tot_txt = human_size(total) if total else human_size(got)
                        task.pct, task.speed, task.eta, task.total = pct, sp_txt, eta, tot_txt
                        self.q.put(("progress", (tid, pct, sp_txt, eta, tot_txt)))
                        last = now
            os.replace(tmp, dest)
            self.q.put(("log", ("ok", "已下载视频：%s" % os.path.basename(dest))))

            if o.get("mode") == "audio":
                if self._ffmpeg:
                    fmt = o.get("audio_fmt", "mp3")
                    self.q.put(("state", (tid, "post", "提取音频…")))
                    audio_out = os.path.join(out_dir,
                                             os.path.splitext(os.path.basename(dest))[0] + "." + fmt)
                    cmd = [self._ffmpeg, "-y", "-i", dest, "-vn"] + audio_encode_args(fmt) + [audio_out]
                    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       creationflags=CREATE_NO_WINDOW if IS_WIN else 0)
                    if r.returncode == 0 and os.path.isfile(audio_out):
                        try:
                            os.remove(dest)
                        except Exception:
                            pass
                        task.out_file = audio_out
                    else:
                        self.q.put(("log", ("warn", "音频转换失败，已保留原视频文件")))
                else:
                    self.q.put(("log", ("warn", "未安装 ffmpeg，无法转换为音频，已保留原视频文件")))

            self.q.put(("progress", (tid, 100.0, "", "", "")))
            self.q.put(("done", (tid, True, "完成")))
        except Exception as ex:
            msg = str(ex)
            try:
                if task.out_file and os.path.exists(task.out_file + ".part"):
                    os.remove(task.out_file + ".part")
            except Exception:
                pass
            if msg == "已取消":
                self.q.put(("done", (tid, None, "已取消")))
            else:
                self.q.put(("log", ("err", "抖音解析失败：%s" % msg)))
                self.q.put(("done", (tid, False, msg)))

    def _handle_line(self, task, line):
        if line.startswith("WB|"):
            parts = line.split("|")
            try:
                status = parts[1]
                pct = parse_pct(parts[2])
                speed = parts[3].strip()
                eta = parts[4].strip()
                total = parts[5].strip()
            except Exception:
                return
            if status in ("downloading", "finished") or pct > 0:
                task.pct, task.speed, task.eta, task.total = pct, speed, eta, total
                self.q.put(("progress", (task.tid, pct, speed, eta, total)))
            return

        if line.startswith("[download] Destination:"):
            path = line.split("Destination:", 1)[1].strip()
            if not os.path.isabs(path):
                path = os.path.join(task.opts.get("out_dir", ""), path)
            task.out_file = path
            name = os.path.splitext(os.path.basename(path))[0]
            name = re.sub(r"\.f\d+$", "", name)
            title = task.title or name
            self.q.put(("title", (task.tid, title, self._meta_of(task))))
            return

        if line.startswith("[Merger]"):
            if "Merging formats into" in line:
                merged = line.split("Merging formats into", 1)[1].strip().strip('"')
                if not os.path.isabs(merged):
                    merged = os.path.join(task.opts.get("out_dir", ""), merged)
                task.out_file = merged
            self.q.put(("state", (task.tid, "post", "合并音视频…")))
            self.q.put(("log", ("info", line)))
            return

        m = re.match(r"\[download\] Downloading item (\d+) of (\d+)", line)
        if m:
            task.item_cur, task.item_total = int(m.group(1)), int(m.group(2))
            self.q.put(("meta", (task.tid, "第 %s / %s 个" % (m.group(1), m.group(2)))))
            return

        if line.startswith("[ExtractAudio]"):
            self.q.put(("state", (task.tid, "post", "转换音频…")))
            self.q.put(("log", ("info", line)))
            return
        if line.startswith(("[EmbedThumbnail]", "[Metadata]", "[ThumbnailsConvertor]",
                            "[FixupM3u8]", "[FixupTimestamp]", "[VideoConvertor]")):
            self.q.put(("state", (task.tid, "post", "写入附属信息…")))
            return
        if "has already been downloaded" in line:
            task.pct = 100.0
            self.q.put(("progress", (task.tid, 100.0, "", "", "")))
            self.q.put(("log", ("ok", "文件已存在，跳过下载")))
            return
        if line.startswith("ERROR:"):
            task.errors.append(line[6:].strip())
            self.q.put(("log", ("err", line)))
            self.q.put(("state", (task.tid, "error", "出错")))
            low = line.lower()
            if not self._ffmpeg and ("format is not available" in low or "ffmpeg" in low
                                     or "merging" in low):
                self.q.put(("log", ("warn", "提示：该任务需要 ffmpeg 合并音视频，"
                                            "点右下角「工具」可一键安装。")))
            is_yt = ("youtube.com" in task.domain or "youtu.be" in task.domain)
            hint = ""
            if "not a bot" in low or "sign in to confirm" in low:
                hint = ("YouTube 判定当前网络是机器人（IP 风控），必须带登录态 Cookies："
                        "① 在「高级选项」用「Cookies 文件」填浏览器导出的 cookies.txt（推荐，"
                        "浏览器开着也能用）；② 或完全退出浏览器后用「Cookies 来源」读取。")
            elif ("could not copy chrome cookie" in low or "failed to decrypt" in low
                  or ("cookies" in low and "browser" in low)):
                hint = ("读取浏览器 Cookies 失败：浏览器正在运行会锁住 Cookie 数据库，"
                        "请完全退出浏览器（含托盘图标）后重试；也可以把浏览器导出的 "
                        "cookies.txt 填到「高级选项 → Cookies 文件」绕开占用。")
            elif is_yt and any(k in low for k in ("timed out", "connection", "unable to download",
                                                  "ssl", "eof occurred", "name or service",
                                                  "getaddrinfo", "proxy", "403", "429")):
                hint = ("当前网络无法正常访问 YouTube：请在「高级选项 → 代理服务器」"
                        "填写可用代理（例如 http://127.0.0.1:7890）后重试。")
            elif is_yt and any(k in low for k in ("format is not available", "no video formats",
                                                  "only images are available",
                                                  "player response", "nsig", "challenge",
                                                  "js challenge")):
                if self._js_runtimes:
                    hint = ("YouTube 播放器解析结果异常：程序会自动换一组播放器客户端重试；"
                            "若仍失败，请到「工具」把 yt-dlp 更新到最新版后再试。")
                else:
                    hint = ("YouTube 解析受限：缺少 JS 运行时，"
                            "请到「工具」里安装 JS 运行时（QuickJS / Deno）并更新 yt-dlp。")
            if hint:
                self.q.put(("log", ("warn", "提示：" + hint)))
            return
        if line.startswith("WARNING:"):
            self.q.put(("log", ("warn", line)))
            return
        if line.startswith("["):
            self.q.put(("log", ("info", line)))

    def _meta_of(self, task):
        parts = []
        if task.domain:
            parts.append(task.domain)
        if task.is_audio:
            parts.append("音频 → %s" % task.opts.get("audio_fmt", "mp3"))
        else:
            parts.append({"best": "最佳画质", "1080": "≤1080p", "720": "≤720p",
                          "480": "≤480p"}.get(task.opts.get("mode"), ""))
        if task.item_total:
            parts.append("第 %d / %d 个" % (task.item_cur, task.item_total))
        return " · ".join(p for p in parts if p)

    # ---------------- 任务操作
    def cancel_task(self, task):
        task.cancel_flag = True
        if task.tid in self.waiting:
            self.waiting.remove(task.tid)
            task.state = "cancel"
            if task.row:
                task.row.set_state("cancel")
            self._log("已取消：%s" % task.url, "warn")
            self._sync_start_btn()
            return
        p = task.proc
        if p and p.poll() is None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                               creationflags=CREATE_NO_WINDOW,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
            if task.row:
                task.row.set_state("cancel", "正在取消…")
            self._log("正在取消：%s" % task.url, "warn")
        elif task.state in ("running", "post"):
            # 抖音专用通道在应用内解析 / 下载，工作线程轮询 cancel_flag
            if task.row:
                task.row.set_state("cancel", "正在取消…")
            self._log("正在取消：%s" % task.url, "warn")

    def retry_task(self, task):
        """失败任务按当前界面选择的画质 / 选项重新排队下载。"""
        if task.state != "error":
            return
        if not self._ytdlp_cmd:
            self._log("yt-dlp 尚未就绪，无法重新下载，请先在「工具」中安装 yt-dlp", "warn")
            return
        self._save_settings()
        fresh = dict(self._snapshot())
        task.opts = fresh
        task.is_audio = (fresh.get("mode") == "audio")
        task.state = "queued"
        task.cancel_flag = False
        task.proc = None
        task.pct = 0.0
        task.speed = task.eta = task.total = ""
        task.title = ""
        task.errors = []
        task.out_file = ""
        task.item_cur = task.item_total = 0
        row = self.rows.get(task.tid) or task.row
        if row:
            row.reset()
        if task.tid not in self.waiting:
            self.waiting.append(task.tid)
        mode_lbl = next((lbl for val, lbl in MODE_CHOICES if val == fresh.get("mode")),
                        str(fresh.get("mode")))
        self._log("重新下载（按当前设置：%s）：%s" % (mode_lbl, task.url), "info")
        self._dispatch()
        self._update_count()

    def cancel_all(self):
        for t in list(self.tasks):
            if t.state in ("queued", "running", "post"):
                self.cancel_task(t)

    def clear_done(self):
        removed = 0
        for t in list(self.tasks):
            if t.state in ("done", "error", "cancel"):
                if t.row:
                    t.row.destroy()
                self.tasks.remove(t)
                self.rows.pop(t.tid, None)
                removed += 1
        if removed:
            self._log("已清空 %d 个已结束的任务（保留已下载的文件）" % removed, "info")
        self._update_count()
        self._sync_empty_hint()
        self._sync_queue_scroll()

    def _task_output_files(self, task):
        """列出该任务下载到本地、可随任务一起删除的文件（正片 + 同名的字幕/封面/临时分片等）。"""
        found, seen = [], set()

        def add(p):
            if not p:
                return
            try:
                if not os.path.isfile(p):
                    return
                ap = os.path.abspath(p)
            except Exception:
                return
            key = ap.lower()
            if key not in seen:
                seen.add(key)
                found.append(ap)

        out = (task.out_file or "").strip()
        out_dir = (task.opts or {}).get("out_dir") or ""
        add(out)
        bases = []
        if out:
            bases.append(os.path.basename(out))
        if task.title:
            try:
                bases.append(safe_filename(task.title) + ".mp4")
            except Exception:
                pass
        if out_dir and os.path.isdir(out_dir) and bases:
            exts = ("mp4|mkv|webm|mov|flv|avi|m4v|ts|mp3|m4a|opus|flac|wav|aac|ogg|"
                    "jpg|jpeg|png|webp|vtt|srt|ass|lrc|json|description")
            pat = re.compile(r"^(?:f\d+\.)?(?:%s)(?:\.(?:part|ytdl))?$" % exts, re.I)
            lang_pat = re.compile(
                r"^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]+)?\.(?:vtt|srt|ass|lrc)$", re.I)
            try:
                names = os.listdir(out_dir)
            except Exception:
                names = []
            for base in bases:
                stem = os.path.splitext(base)[0]
                if not stem:
                    continue
                prefix = stem.lower() + "."
                cut = len(stem) + 1
                for name in names:
                    low = name.lower()
                    if not low.startswith(prefix):
                        continue
                    rest = name[cut:]
                    if pat.match(rest) or lang_pat.match(rest) or rest.lower() in (
                            "info.json", "description"):
                        add(os.path.join(out_dir, name))
        found.sort(key=lambda p: (
            0 if out and os.path.abspath(out).lower() == p.lower() else 1, p.lower()))
        return found

    def _ask_remove_dialog(self, task, files=None):
        """删除任务前的确认框：可只移除任务、同时删除已下载文件，或取消。"""
        if files is None:
            files = self._task_output_files(task)
        if self.smoke:
            return ("remove", False)
        win = tk.Toplevel(self)
        win.withdraw()
        win.title("删除任务")
        win.configure(bg=T["bg"])
        win.transient(self)
        win.resizable(False, False)
        result = {"v": None}

        def finish(val):
            result["v"] = val
            try:
                win.grab_release()
            except Exception:
                pass
            try:
                win.destroy()
            except Exception:
                pass

        card = Card(win, self)
        card.pack(fill="both", expand=True, padx=self.px(10), pady=self.px(10))
        pad = self.px(18)
        tk.Label(card, text="删除下载任务", bg=T["panel"], fg=T["text"],
                 font=(self.FONT, 12, "bold"), anchor="w").pack(
            fill="x", padx=pad, pady=(self.px(15), self.px(4)))
        name = task.title or task.short_url()
        tk.Label(card, text=task.app_truncate(name, 54), bg=T["panel"], fg=T["sub"],
                 font=(self.FONT, 9), anchor="w", justify="left",
                 wraplength=self.px(420)).pack(fill="x", padx=pad)

        if task.state in ("queued", "running", "post"):
            info = "任务尚未完成，删除会先取消下载。"
        elif files:
            info = "检测到该任务下载到本地的文件。是否同时删除原文件？"
        else:
            info = "该任务没有已下载到本地的文件，确定从下载队列中移除吗？"
        tk.Label(card, text=info, bg=T["panel"], fg=T["text"], font=(self.FONT, 10),
                 anchor="w", justify="left", wraplength=self.px(420)).pack(
            fill="x", padx=pad, pady=(self.px(10), 0))

        if files:
            total = 0
            lines = []
            for p in files[:4]:
                try:
                    sz = os.path.getsize(p)
                except Exception:
                    sz = 0
                total += sz
                lines.append("  %s   %s" % (task.app_truncate(os.path.basename(p), 40),
                                             human_size(sz)))
            if len(files) > 4:
                lines.append("  … 共 %d 个文件，合计 %s" % (len(files), human_size(total)))
            box = tk.Frame(card, bg=T["panel_hi"], highlightbackground=T["border"],
                           highlightthickness=1)
            box.pack(fill="x", padx=pad, pady=(self.px(9), 0))
            tk.Label(box, text="\n".join(lines), bg=T["panel_hi"], fg=T["sub"],
                     font=(self.MONO, 9), anchor="w", justify="left").pack(
                fill="x", padx=self.px(10), pady=self.px(8))
            tk.Label(card, text="「仅移除任务」会保留这些文件；删除后无法恢复。",
                     bg=T["panel"], fg=T["muted"], font=(self.FONT, 9),
                     anchor="w").pack(fill="x", padx=pad, pady=(self.px(7), 0))

        btns = tk.Frame(card, bg=T["panel"])
        btns.pack(fill="x", padx=pad, pady=(self.px(14), self.px(14)))
        if files:
            RButton(btns, "删除文件并移除", command=lambda: finish(("remove", True)),
                    app=self, height=self.px(32), radius=8, style="solid",
                    pad=self.px(13), font=(self.FONT, 9)).pack(side="right")
        RButton(btns, "仅移除任务" if files else "移除任务",
                command=lambda: finish(("remove", False)), app=self, height=self.px(32),
                radius=8, style="soft", surface=T["panel"], pad=self.px(13),
                font=(self.FONT, 9)).pack(side="right",
                                           padx=(0, self.px(8)) if files else (0, 0))
        RButton(btns, "取消", command=lambda: finish(None), app=self, height=self.px(32),
                radius=8, style="ghost", surface=T["panel"], pad=self.px(13),
                font=(self.FONT, 9)).pack(side="right", padx=(0, self.px(8)))

        win.protocol("WM_DELETE_WINDOW", lambda: finish(None))
        win.bind("<Escape>", lambda e: finish(None))
        win.update_idletasks()
        w = max(self.px(460), win.winfo_reqwidth())
        h = win.winfo_reqheight()
        ax, ay, aw, ah = self._work_area()
        mx, my = self.winfo_rootx(), self.winfo_rooty()
        mw, mh = self.winfo_width(), self.winfo_height()
        x = mx + max(0, (mw - w) // 2)
        y = my + max(0, (mh - h) // 3)
        x = max(ax + self.px(8), min(x, ax + aw - w - self.px(8)))
        y = max(ay + self.px(8), min(y, ay + ah - h - self.px(8)))
        win.geometry("%dx%d+%d+%d" % (w, h, x, y))
        self._apply_popup_icon(win)
        self._paint_window_bg_dark(win)
        self._set_dark_titlebar(win)
        win.deiconify()
        win.lift()
        win.grab_set()
        try:
            win.focus_force()
        except Exception:
            pass
        self.wait_window(win)
        return result["v"]

    def _delete_task_files(self, task, files=None):
        """删除任务对应的本地文件，返回 (已删除列表, 失败列表)。"""
        if files is None:
            files = self._task_output_files(task)
        deleted, failed = [], []
        for p in files:
            try:
                os.remove(p)
                deleted.append(p)
            except FileNotFoundError:
                pass
            except Exception as ex:
                failed.append((p, str(ex)))
        if deleted:
            names = "、".join(os.path.basename(p) for p in deleted[:3])
            more = "" if len(deleted) <= 3 else " 等 %d 个文件" % len(deleted)
            self._log("已删除下载文件：%s%s" % (names, more), "ok")
        if failed:
            self._log("删除文件失败：%s" % "；".join(os.path.basename(p) for p, _ in failed),
                      "warn")
            if not self.smoke:
                messagebox.showwarning(
                    "部分文件删除失败",
                    "以下文件无法删除（可能正被其它程序占用）：\n" +
                    "\n".join(os.path.basename(p) for p, _ in failed[:5]),
                    parent=self)
        return deleted, failed

    def remove_task(self, task, delete_files=False, ask=True):
        files = []
        if ask:
            files = self._task_output_files(task)
            choice = self._ask_remove_dialog(task, files)
            if not choice:
                return False
            delete_files = bool(choice[1])
        active = task.state in ("queued", "running", "post")
        if active:
            try:
                self.cancel_task(task)
            except Exception:
                pass
        if task.tid in self.waiting:
            self.waiting.remove(task.tid)
        if task.row:
            try:
                task.row.destroy()
            except Exception:
                pass
            task.row = None
        if task in self.tasks:
            self.tasks.remove(task)
        self.rows.pop(task.tid, None)
        self._update_count()
        self._refresh_status()
        self._sync_empty_hint()
        self._sync_queue_scroll()
        if delete_files and files:
            self._delete_task_files(task, files)
        return True

    def _sync_empty_hint(self):
        if self.tasks:
            if self.empty_hint.winfo_manager():
                self.empty_hint.pack_forget()
        else:
            if not self.empty_hint.winfo_manager():
                self.empty_hint.pack(expand=True)
            self.q_canvas.yview_moveto(0)
        self._sync_queue_scroll()

    def _update_count(self):
        n = len(self.tasks)
        running = self._running_count()
        txt = str(n)
        if running:
            txt += " · 进行中 %d" % running
        if self.lbl_count.cget("text") != txt:
            self.lbl_count.configure(text=txt)

    # ---------------- 事件泵
    def _pump(self):
        try:
            for _ in range(300):
                kind, payload = self.q.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        except Exception:
            self._log("界面事件处理异常", "err")
        self._refresh_status()
        if not self._closing:
            self.after(90, self._pump)

    def _handle_event(self, kind, payload):
        if kind == "log":
            level, text = payload
            self._log(text, level, raw=True)
            return
        if kind == "inst_prog":
            _, pct, got, total, speed = payload
            self._inst_progress(pct, got, total, speed)
            return
        if kind == "inst_phase":
            _, text = payload
            self._set_inst_text(text)
            self._refresh_tools_ui()
            return
        if kind == "inst_done":
            self._handle_inst_done(payload)
            return
        if kind == "update_avail":
            comp, latest = payload
            self._prompt_update(comp, latest)
            return
        if kind == "tool_checked":
            self._handle_tool_checked(payload)
            return
        if kind == "tools":
            yt_cmd, yt_ver, ff, ff_ver = payload
            self._ytdlp_cmd, self._ytdlp_ver = yt_cmd, yt_ver
            self._ffmpeg, self._ffmpeg_ver = ff, ff_ver
            if yt_ver:
                self.chip_yt.set("yt-dlp %s" % yt_ver, "ok")
            else:
                self.chip_yt.set("yt-dlp 安装中…", "warn")
            if ff_ver:
                self.chip_ff.set("ffmpeg %s" % ff_ver.split("-")[0], "ok")
            else:
                self.chip_ff.set("ffmpeg 安装中…", "warn")
            self._log("yt-dlp：%s" % (" ".join(yt_cmd) if yt_cmd else "未找到"),
                      "ok" if yt_cmd else "warn")
            self._log("ffmpeg：%s" % (ff or "未找到"), "ok" if ff else "warn")
            if self._js_runtimes:
                parts = []
                for r in self._js_runtimes:
                    nm, _, pth = r.partition(":")
                    extra = (" · " + self._qjs_ver) if (nm == "quickjs" and self._qjs_ver) else ""
                    parts.append("%s（%s%s）" % (nm, pth, extra))
                self._log("JS 运行时：%s" % "，".join(parts), "ok")
            else:
                self._log("JS 运行时：未找到（YouTube 可能需要，可在「工具」里安装 QuickJS）", "warn")
            self._tools_ready = True
            self._after_tools()
            return
        tid = payload[0] if isinstance(payload, tuple) else payload
        row = self.rows.get(tid)
        task = self._find_task(tid)
        if kind == "progress" and row:
            _, pct, speed, eta, total = payload
            row.set_progress(pct, speed, eta, total)
            row.set_state("running", "下载中")
        elif kind == "title":
            _, title, meta = payload
            if task:
                task.title = title
            if row:
                row.set_title(title, meta or None)
        elif kind == "meta":
            if row:
                row.set_meta(payload[1])
        elif kind == "state":
            _, state, text = payload
            if task:
                task.state = state
            if row:
                row.set_state(state, text)
        elif kind == "done":
            _, ok, msg = payload
            if task:
                if ok is None:
                    task.state = "cancel"
                elif ok:
                    task.state = "done"
                else:
                    task.state = "error"
            if row:
                if ok is None:
                    row.set_state("cancel")
                elif ok and task is not None and re.search(
                        r"\.f\d+\.", os.path.basename(task.out_file or "")):
                    task.state = "error"
                    row.set_state("error", "未合并")
                    row.set_meta("已下载分离的音视频流，但缺少 ffmpeg 无法合并 —— "
                                 "安装 ffmpeg 后点「重新下载」")
                    self._log("缺少 ffmpeg：已下载分离流但未合并，请安装 ffmpeg 后重试",
                              "err")
                elif ok:
                    row.set_state("done")
                    if task is not None and not task.title:
                        row.set_title(os.path.basename(task.out_file or "下载完成"))
                else:
                    row.set_state("error", "失败")
                    row.set_meta(msg[:66] + " · 可点「重新下载」按当前设置重试")
            self._log("%s — %s" % (("完成" if ok else ("已取消" if ok is None else "失败")), msg),
                      "ok" if ok else ("warn" if ok is None else "err"))
            self._dispatch()
            self._update_count()
            if self._all_done():
                self._beep()

    def _all_done(self):
        if any(t.state in ("queued", "running", "post") for t in self.tasks):
            return False
        return bool(self.tasks)

    def _beep(self):
        try:
            import winsound
            winsound.MessageBeep(0x00000040)
        except Exception:
            pass

    def _refresh_status(self):
        tasks = self.tasks
        self._update_count()
        if not tasks:
            self.lbl_total.configure(text="就绪")
            self.lbl_speed.configure(text="")
            self._draw_total_bar(0)
            return
        done = sum(1 for t in tasks if t.state == "done")
        active = [t for t in tasks if t.state in ("running", "post")]
        total_pct = sum(100.0 if t.state == "done" else t.pct for t in tasks) / len(tasks)
        self._draw_total_bar(total_pct)
        if active:
            speed = sum(parse_speed(t.speed) for t in active)
            self.lbl_speed.configure(text="↓ %s/s" % human_size(speed) if speed else "")
            state = "处理中" if any(t.state == "post" for t in active) else "下载中"
            self.lbl_total.configure(
                text="%s · 已完成 %d / %d · 整体 %.0f%%" % (state, done, len(tasks), total_pct))
        else:
            self.lbl_speed.configure(text="")
            self.lbl_total.configure(text="已完成 %d / %d" % (done, len(tasks)))

    def _draw_total_bar(self, pct):
        c = self.pb_total
        c.delete("all")
        w = self.px(180)
        h = self.px(6)
        r = h / 2.0
        rr(c, 0, 0, w - 1, h - 1, r, fill=T["track"], outline="")
        if pct > 0:
            rr(c, 0, 0, max(h, (w - 1) * pct / 100.0), h - 1, r, fill=T["accent"], outline="")

    # ---------------- 日志
    def _log(self, text, level="info", raw=False):
        if not hasattr(self, "txt_log"):
            self._log_pending.append((text, level))
            return
        self._append_log(text, level)

    def _append_log(self, text, level="info"):
        try:
            self.txt_log.configure(state="normal")
            for line in str(text).splitlines() or [""]:
                self.txt_log.insert("end", time.strftime("%H:%M:%S "), ("t",))
                self.txt_log.insert("end", line + "\n", (level if level in
                                                         ("info", "ok", "warn", "err", "cmd")
                                                         else "info",))
            n = int(self.txt_log.index("end-1c").split(".")[0])
            if n > 900:
                self.txt_log.delete("1.0", "%d.0" % (n - 800))
            self.txt_log.configure(state="disabled")
            self.txt_log.see("end")
        except Exception:
            pass

    def _copy_log(self):
        try:
            self.clipboard_clear()
            self.clipboard_append(self.txt_log.get("1.0", "end").strip())
        except Exception:
            pass

    def _clear_log(self):
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

    # ---------------- 工具检测
    def _detect_tools(self):
        yt_cmd, yt_ver = self._find_ytdlp()
        ff, ff_ver = self._find_ffmpeg()
        self._js_runtimes = find_js_runtimes()
        qjs = os.path.join(BIN_DIR, "qjs.exe")
        self._qjs_ver = self._probe_qjs(qjs) if os.path.isfile(qjs) else None
        self.q.put(("tools", (yt_cmd, yt_ver, ff, ff_ver)))

    def _find_ytdlp(self):
        """只用软件目录 bin\\ 里的 yt-dlp.exe，避免误认系统里其他位置。"""
        local = os.path.join(BIN_DIR, "yt-dlp.exe")
        if os.path.isfile(local):
            ver = self._probe_ytdlp(local)
            if ver:
                return [local], ver
        return None, None

    def _find_ffmpeg(self):
        """只用软件目录 bin\\ 里的 ffmpeg.exe。"""
        local = os.path.join(BIN_DIR, "ffmpeg.exe")
        if os.path.isfile(local):
            ver = self._probe_ffmpeg(local)
            if ver:
                return local, ver
        return None, None

    # ---------------- 依赖自动安装 / 版本检查
    def _after_tools(self):
        """依赖检测结果出来后：缺什么就自动装最新版，齐了再检查更新。"""
        if self._closing:
            return
        self._refresh_tools_ui()

        missing = [k for k, v in (("ytdlp", self._ytdlp_cmd),
                                  ("ffmpeg", self._ffmpeg),
                                  ("jsrt", self._js_runtimes)) if not v]
        todo = [k for k in missing if k not in self._auto_tried]

        if todo and not self.offline:
            self._auto_tried.update(todo)
            names = "、".join(self._kind_name(k) for k in todo)
            self._log("正在自动安装最新版 %s …" % names, "cmd")
            for k in todo:
                self._start_install(k, auto=True)
            return

        if self._pending_start and self._ytdlp_cmd:
            self._pending_start = False
            self.after(200, self.start_downloads)

        if self._autostart and self._ytdlp_cmd and not self._running_count():
            url, self._autostart = self._autostart, ""
            self._hide_placeholder()
            self._set_url_text(url)
            self.after(300, self.start_downloads)

        if not self.offline:
            threading.Thread(target=self._check_updates, daemon=True).start()

    def _latest_ytdlp_version(self):
        """多源查询 yt-dlp 最新版本：GitHub API（直连/镜像）优先，PyPI 兜底。"""
        for kind, url in YTDLP_VER_URLS:
            try:
                if kind == "github":
                    # release JSON 很大，只读头部找 tag_name 即可
                    req = urllib.request.Request(
                        url, headers=dict(UA, Accept="application/vnd.github+json"))
                    buf = b""
                    with urllib.request.urlopen(req, timeout=12) as r:
                        while len(buf) < 65536:
                            chunk = r.read(8192)
                            if not chunk:
                                break
                            buf += chunk
                    txt = buf.decode("utf-8", "replace")
                    m = re.search(r'"tag_name"\s*:\s*"v?([^"]+)"', txt)
                    ver = m.group(1).strip() if m else ""
                else:
                    req = urllib.request.Request(
                        url, headers=dict(UA, Accept="application/json"))
                    with urllib.request.urlopen(req, timeout=20) as r:
                        d = json.load(r)
                    ver = ((d.get("info") or {}).get("version") or "").strip()
                ver = ver.lstrip("v")
                if re.match(r"^\d{4}\.\d{2}\.\d{2}", ver):
                    return ver
            except Exception:
                continue
        return None

    def _latest_qjs_version(self):
        """查询 QuickJS-ng 最新版本：GitHub API 优先，gh-proxy 镜像兜底。"""
        for url in QJS_VER_URLS:
            try:
                req = urllib.request.Request(url, headers=dict(UA))
                with urllib.request.urlopen(req, timeout=12) as r:
                    d = json.load(r)
                tag = (d.get("tag_name") or "").strip()
                m = re.search(r"(\d+\.\d+\.\d+)", tag)
                if m:
                    return m.group(1)
            except Exception:
                continue
        return None

    def _latest_ffmpeg_version(self):
        for url in FFMPEG_VER_URLS:
            try:
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=15) as r:
                    txt = r.read(200).decode("utf-8", "replace").strip()
                m = re.search(r"\d+(?:\.\d+)+", txt)
                if m:
                    return m.group(0)
            except Exception:
                continue
        return None

    def _check_updates(self):
        """只在后台比较版本号，发现新版才回到主线程提示。"""
        try:
            if self._ytdlp_ver and "ytdlp" not in self._update_checked:
                self._update_checked.add("ytdlp")
                latest = self._latest_ytdlp_version()
                if latest and _ver_newer(latest, self._ytdlp_ver):
                    self.q.put(("update_avail", ("ytdlp", latest)))
            if self._ffmpeg_ver and "ffmpeg" not in self._update_checked:
                self._update_checked.add("ffmpeg")
                latest = self._latest_ffmpeg_version()
                if latest and _ver_newer(latest, self._ffmpeg_ver, limit=2):
                    self.q.put(("update_avail", ("ffmpeg", latest)))
        except Exception as ex:
            self.q.put(("log", ("warn", "检查更新失败：%s" % ex)))

    def _prompt_update(self, comp, latest):
        is_yt = comp == "ytdlp"
        name = "yt-dlp" if is_yt else "ffmpeg"
        cur = self._ytdlp_ver if is_yt else self._ffmpeg_ver
        if self.settings.get("skip_" + comp) == latest:
            return
        self._log("%s 有新版本 %s（当前 %s）" % (name, latest, cur or "未知"), "warn")
        if is_yt:
            self.chip_yt.set("yt-dlp %s · 可更新" % (cur or ""), "warn")
        else:
            self.chip_ff.set("ffmpeg %s · 可更新" % ((cur or "").split("-")[0]), "warn")
        if self.smoke or self.offline:
            return
        ans = messagebox.askyesno(
            "发现新版本",
            "%s 有新版本可用。\n\n当前版本：%s\n最新版本：%s\n\n"
            "更新约需 1~2 分钟，安装完成后即可继续使用。\n是否现在更新？"
            % (name, cur or "未知", latest), parent=self)
        if ans:
            self._start_install(comp, auto=False)
        else:
            self.settings["skip_" + comp] = latest
            self._save_settings()
            self._log("已跳过 %s %s 的更新，可在「工具」里手动更新" % (name, latest), "warn")

    def _refresh_tools_ui(self):
        if not self._tools_ui:
            return
        try:
            self._tools_ui[1]()
        except Exception:
            self._tools_ui = None

    def _kind_name(self, kind):
        return {"ytdlp": "yt-dlp", "ffmpeg": "ffmpeg", "jsrt": "JS 运行时"}.get(kind, kind)

    def _start_install(self, kind, auto=True):
        """下载安装 / 更新依赖，进度显示在顶部进度条里。"""
        if self._closing or self.offline:      # offline 仅用于开发调试
            return
        if self._installing == kind:
            return
        if self._installing:
            if kind not in self._install_queue:
                self._install_queue.append(kind)
            return
        name = self._kind_name(kind)
        self._installing = kind
        self._install_kind_auto = auto
        self._show_inst_bar("正在获取最新版 %s …" % name)
        self._set_inst_text("正在连接服务器，获取最新版 %s …" % name)
        self._log("开始下载最新版 %s …" % name, "cmd")
        threading.Thread(target=self._install_worker, args=(kind,),
                         daemon=True).start()

    def _install_worker(self, kind):
        name = self._kind_name(kind)
        try:
            os.makedirs(BIN_DIR, exist_ok=True)
            if kind == "jsrt":
                dest = os.path.join(BIN_DIR, "qjs.exe")
                latest = self._latest_qjs_version()
                urls = qjs_download_urls(latest or QJS_PINNED_VER)
                last = None
                for url in urls:
                    try:
                        self.q.put(("inst_phase", (kind, "正在下载最新版 JS 运行时（约 2MB）…")))
                        self._download_file(url, dest, kind, name)
                        last = None
                        break
                    except Exception as ex:
                        last = ex
                        self.q.put(("inst_phase", (kind, "下载源不可用，正在换源重试 …")))
                if last:
                    raise last
                ver = self._probe_qjs(dest)
                if not ver:
                    raise RuntimeError("下载的 JS 运行时无法运行")
                self.q.put(("inst_done", (kind, True, ver, "")))
                return
            if kind == "ytdlp":
                dest = os.path.join(BIN_DIR, "yt-dlp.exe")
                err = None
                ok = False
                for url in YTDLP_URLS:
                    for attempt in range(1, 3):
                        try:
                            self.q.put(("inst_phase",
                                        (kind, "正在下载最新版 yt-dlp …" if attempt == 1
                                         else "网络不稳定，正在重试（%d/2）…" % attempt)))
                            self._download_file(url, dest, kind, name)
                            err, ok = None, True
                            break
                        except Exception as ex:
                            err = ex
                            time.sleep(1.2 * attempt)
                    if ok:
                        break
                    self.q.put(("inst_phase", (kind, "下载源不可用，正在换源重试 …")))
                if not ok:
                    raise err or RuntimeError("所有下载源都失败了")
                self.q.put(("inst_phase", (kind, "正在校验 yt-dlp.exe …")))
                ver = self._probe_ytdlp(dest)
                if not ver:
                    raise RuntimeError("下载的 yt-dlp.exe 无法运行")
                self.q.put(("inst_done", (kind, True, ver, "")))
                return

            last_err = ""
            zpath = os.path.join(BIN_DIR, "_ffmpeg.zip")
            for url in FFMPEG_URLS:
                try:
                    for attempt in range(1, 3):
                        try:
                            self._download_file(url, zpath, kind, name)
                            break
                        except Exception:
                            if attempt == 2:
                                raise
                            self.q.put(("inst_phase", (kind, "网络不稳定，正在重试 …")))
                            time.sleep(1.5)
                    self.q.put(("inst_phase", (kind, "正在解压 ffmpeg …")))
                    wanted = ("ffmpeg.exe", "ffprobe.exe")   # ffplay 用不到，不占空间
                    with zipfile.ZipFile(zpath) as z:
                        for info in z.infolist():
                            base = os.path.basename(info.filename)
                            if base in wanted:
                                with z.open(info) as src, \
                                        open(os.path.join(BIN_DIR, base), "wb") as dst:
                                    shutil.copyfileobj(src, dst)
                    try:
                        os.remove(zpath)
                    except Exception:
                        pass
                    if not os.path.isfile(os.path.join(BIN_DIR, "ffmpeg.exe")):
                        raise RuntimeError("压缩包内未找到 ffmpeg.exe")
                    ver = self._probe_ffmpeg(os.path.join(BIN_DIR, "ffmpeg.exe"))
                    self.q.put(("inst_done", (kind, True, ver, "")))
                    return
                except Exception as ex:
                    last_err = str(ex)
                    try:
                        if os.path.exists(zpath):
                            os.remove(zpath)
                    except Exception:
                        pass
                    self.q.put(("inst_phase", (kind, "下载源不可用，正在换源重试 …")))
            raise RuntimeError(last_err or "所有下载源都失败了")
        except Exception as ex:
            self.q.put(("inst_done", (kind, False, None, str(ex))))

    def _probe_ytdlp(self, path):
        try:
            r = subprocess.run([path, "--version"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=40,
                               creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                out = r.stdout.decode("utf-8", "replace").strip().splitlines()
                if out:
                    return out[0].strip()
        except Exception:
            pass
        return None

    def _probe_ffmpeg(self, path):
        try:
            r = subprocess.run([path, "-version"], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=20,
                               creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0:
                line = r.stdout.decode("utf-8", "replace").splitlines()[0]
                m = re.search(r"version\s+(\S+)", line)
                return m.group(1) if m else "ok"
        except Exception:
            pass
        return None

    def _probe_qjs(self, path):
        try:
            r = subprocess.run([path, "--help"], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=15,
                               creationflags=CREATE_NO_WINDOW)
            txt = (r.stdout or b"").decode("utf-8", "replace")
            m = re.search(r"QuickJS[^\n]*?([\d]+\.[\d]+\.[\d]+)", txt)
            if m:
                return "QuickJS " + m.group(1)
            if "QuickJS" in txt:
                return "QuickJS"
        except Exception:
            pass
        return None

    def _handle_inst_done(self, payload):
        kind, ok, ver, err = payload
        name = self._kind_name(kind)
        auto = self._install_kind_auto
        self._installing = None

        if ok:
            ver_txt = ver or "最新版"
            self._log("%s 已安装 / 更新到 %s" % (name, ver_txt), "ok")
            self._tool_notice(kind, "✓ 已更新到 %s" % ver_txt, "ok")
            popup = None if auto else "%s 已更新到 %s，可以直接使用。" % (name, ver_txt)
            self._finish_inst_bar(True, "✓  %s 已是最新版 %s" % (name, ver_txt),
                                  hide_after=7000, popup=popup)
        else:
            self._tool_notice(kind, "✕ 安装失败：%s" % (err or ""), "err")
            if kind == "ytdlp":
                self.chip_yt.set("yt-dlp 未安装", "err")
            elif kind == "ffmpeg":
                self.chip_ff.set("ffmpeg 未安装", "warn")
            self._log("%s 安装失败：%s" % (name, err), "err")
            self._finish_inst_bar(False, "✕  %s 安装失败：" % name + (err or "")[:70],
                                  hide_after=None)
            if not self.smoke:
                messagebox.showerror(
                    "安装失败",
                    "%s 自动下载失败：\n\n%s\n\n可在「工具」里点「更新到最新版」"
                    "重试，或检查网络 / 代理后再试。" % (name, err), parent=self)

        threading.Thread(target=self._detect_tools, daemon=True).start()
        if self._install_queue:
            nxt = self._install_queue.pop(0)
            self.after(500, lambda: self._start_install(nxt))


    # ---------------- 工具对话框
    def _open_tools(self):
        if self._tools_ui:
            dlg = self._tools_ui[0]
            try:
                dlg.deiconify()
                dlg.lift()
                dlg.focus_force()
                return
            except Exception:
                self._tools_ui = None

        dlg = tk.Toplevel(self)
        dlg.withdraw()                      # 隐藏状态下排版，避免从屏幕左上角闪一下
        dlg.title("工具与依赖")
        dlg.configure(bg=T["bg"])
        dlg.transient(self)
        dlg.resizable(False, False)
        try:
            dlg.iconbitmap(os.path.join(ASSET_DIR, "icon.ico"))
        except Exception:
            pass

        def close():
            self._tools_ui = None
            self._tool_notices = {}
            self._tool_notice_custom.clear()
            dlg.destroy()

        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.bind("<Escape>", lambda e: close())

        tk.Label(dlg, text="工具与依赖", bg=T["bg"], fg=T["text"],
                 font=(self.FONT, 13, "bold")).pack(anchor="w", padx=self.px(20),
                                                    pady=(self.px(16), self.px(4)))
        tk.Label(dlg, text="依赖统一放在软件目录的 bin\\ 里，随程序一起搬动；"
                           "启动时会自动检查并安装最新版。",
                 bg=T["bg"], fg=T["muted"], font=(self.FONT, 9)
                 ).pack(anchor="w", padx=self.px(20), pady=(0, self.px(12)))

        views = {}
        self._tool_notices = {}
        self._tool_notice_custom.clear()

        def block(key, title, ver_fn, btn_defs):
            card = Card(dlg, self)
            card.pack(fill="x", padx=self.px(18), pady=(0, self.px(10)))
            pad = self.px(13)
            head = tk.Frame(card, bg=T["panel"])
            head.pack(fill="x", padx=pad, pady=(pad, self.px(4)))
            tk.Label(head, text=title, bg=T["panel"], fg=T["text"],
                     font=(self.FONT, 10, "bold")).pack(side="left")
            val = tk.Label(head, text=ver_fn()[0], bg=T["panel"],
                           fg=T["ok"] if ver_fn()[1] else T["err"], font=(self.FONT, 9))
            val.pack(side="right")
            path_lbl = tk.Label(card, text=ver_fn()[2], bg=T["panel"], fg=T["sub"],
                                font=(self.MONO, 9), anchor="w", wraplength=self.px(566))
            path_lbl.pack(fill="x", padx=pad, pady=(0, self.px(8)))
            brow = tk.Frame(card, bg=T["panel"])
            brow.pack(fill="x", padx=pad, pady=(0, self.px(4)))
            for text, cmd, style in btn_defs:
                RButton(brow, text, command=cmd, app=self, height=self.px(28),
                        radius=8, style=style, pad=self.px(14),
                        font=(self.FONT, 9)).pack(side="left", padx=(0, self.px(10)))
            tk.Label(brow, text="先检测版本，已是最新则不会重复下载",
                     bg=T["panel"], fg=T["muted"], font=(self.FONT, 8)
                     ).pack(side="left")
            ready = ver_fn()[1]
            notice = tk.Label(card, text="已就绪，点上方按钮可重新检测是否有新版" if ready
                                       else "尚未安装，点上方按钮下载到软件目录",
                              bg=T["panel"], fg=T["sub"],
                              font=(self.FONT, 9), anchor="w",
                              wraplength=self.px(566))
            notice.pack(fill="x", padx=pad, pady=(0, pad))
            views[key] = (val, path_lbl)
            self._tool_notices[key] = notice

        def yt_info():
            if self._ytdlp_ver:
                return ("已就绪 · %s" % self._ytdlp_ver, True,
                        " ".join(self._ytdlp_cmd or []))
            if self._installing == "ytdlp":
                return ("正在安装最新版…", False, "安装完成后这里会显示版本")
            return ("未安装", False,
                    os.path.join(BIN_DIR, "yt-dlp.exe") + "  （尚未下载）")

        def ff_info():
            if self._ffmpeg_ver:
                return ("已就绪 · %s" % self._ffmpeg_ver.split("-")[0], True,
                        self._ffmpeg or "")
            if self._installing == "ffmpeg":
                return ("正在安装最新版…", False, "约 110MB，解压后自动就绪")
            return ("未安装（合并高清 / 转音频需要）", False,
                    os.path.join(BIN_DIR, "ffmpeg.exe") + "  （尚未下载）")

        def js_info():
            if self._js_runtimes:
                rt = self._js_runtimes[0]
                name, _, path = rt.partition(":")
                if name == "quickjs":
                    ver = self._qjs_ver or ""
                    return ("已就绪 · %s" % (ver or name), True,
                            os.path.join(BIN_DIR, "qjs.exe"))
                return ("已就绪 · %s" % name, True, path or BIN_DIR)
            if self._installing == "jsrt":
                return ("正在安装最新版…", False, "约 2MB，用于 YouTube 等站点的 JS 挑战")
            return ("未安装（YouTube 解析需要）", False,
                    os.path.join(BIN_DIR, "qjs.exe") + "  （尚未下载）")

        block("ytdlp", "yt-dlp", yt_info, [
            ("更新到最新版", lambda: self._update_tool("ytdlp"), "solid"),
        ])
        block("ffmpeg", "ffmpeg", ff_info, [
            ("更新到最新版", lambda: self._update_tool("ffmpeg"), "solid"),
        ])
        block("jsrt", "JS 运行时（QuickJS）", js_info, [
            ("更新到最新版", lambda: self._update_tool("jsrt"), "solid"),
        ])

        def refresh():
            for key, fn in (("ytdlp", yt_info), ("ffmpeg", ff_info), ("jsrt", js_info)):
                v = views.get(key)
                if not v:
                    continue
                text, ok, path = fn()
                v[0].configure(text=text, fg=T["ok"] if ok else T["err"])
                v[1].configure(text=path)
                n = self._tool_notices.get(key)
                if n is not None and key not in self._tool_notice_custom:
                    # 还没点过按钮：说明行跟随「已装 / 未装」自动更新
                    n.configure(text="已就绪，点上方按钮可重新检测是否有新版" if ok
                                    else "尚未安装，点上方按钮下载到软件目录",
                                fg=T["sub"])

        self._tools_ui = (dlg, refresh)
        refresh()

        tk.Label(dlg, text="提示：会员 / 登录内容可在「高级选项 → Cookies 来源」读取浏览器登录态。",
                 bg=T["bg"], fg=T["muted"], font=(self.FONT, 9), anchor="w"
                 ).pack(fill="x", padx=self.px(20), pady=(self.px(2), 0))
        RButton(dlg, "关闭", command=close, app=self, height=self.px(32),
                radius=9, style="ghost", surface=T["bg"], pad=self.px(28),
                font=(self.FONT, 10)).pack(pady=self.px(12))

        # 先排版再按实际需要确定尺寸；位置算好后一次性显示，避免先出现在左上角再跳动
        dlg.update_idletasks()
        w = min(max(self.px(620), dlg.winfo_reqwidth()), self.px(780))
        h = dlg.winfo_reqheight()
        ax, ay, aw, ah = self._work_area()
        mx, my = self.winfo_rootx(), self.winfo_rooty()
        mw, mh = self.winfo_width(), self.winfo_height()
        if mw <= 1 or mh <= 1:
            x = ax + max(0, (aw - w) // 2)
            y = ay + max(0, (ah - h) // 2)
        else:
            x = mx + max(0, (mw - w) // 2)
            y = my + max(0, (mh - h) // 2)
        x = max(ax + self.px(8), min(x, ax + aw - w - self.px(8)))
        y = max(ay + self.px(8), min(y, ay + ah - h - self.px(8)))
        dlg.geometry("%dx%d+%d+%d" % (w, h, x, y))
        try:
            # Tk 的 +x+y 对齐的是外框，去掉标题栏 / 边框偏移让内容区真正居中
            dlg.update_idletasks()
            dx = dlg.winfo_rootx() - x
            dy = dlg.winfo_rooty() - y
            if dx or dy:
                dlg.geometry("%dx%d+%d+%d" % (w, h, x - dx, y - dy))
        except Exception:
            pass
        self._apply_popup_icon(dlg)
        self._paint_window_bg_dark(dlg)
        self._set_dark_titlebar(dlg)
        dlg.deiconify()
        dlg.lift()
        try:
            dlg.grab_set()
            dlg.focus_force()
        except Exception:
            pass

    def _tool_notice(self, kind, text, level="info"):
        """把操作结果写在对应依赖卡片里，避免点了按钮没反应。"""
        color = {"ok": T["ok"], "err": T["err"], "warn": T["warn"]}.get(level, T["sub"])
        self._tool_notice_custom.add(kind)
        lbl = (self._tool_notices or {}).get(kind)
        if lbl is not None:
            try:
                lbl.configure(text=text, fg=color)
            except Exception:
                pass

    def _update_tool(self, kind):
        """先查最新版：已是最新就提示，不重复下载；落后才下载。"""
        name = self._kind_name(kind)
        if self._installing == kind or kind in self._install_queue:
            self._tool_notice(kind, "正在下载 / 安装中，请稍候…", "warn")
            return
        if self._installing:
            other = self._kind_name(self._installing)
            self._tool_notice(kind, "正在安装 %s，稍后自动处理…" % other, "warn")
            if kind not in self._install_queue:
                self._install_queue.append(kind)
            return
        self._tool_notice(kind, "正在检查最新版本…", "info")
        self._log("检查 %s 最新版本…" % name)
        threading.Thread(target=self._tool_check_worker, args=(kind,),
                         daemon=True).start()

    def _tool_check_worker(self, kind):
        name = self._kind_name(kind)
        try:
            if kind == "ytdlp":
                path = os.path.join(BIN_DIR, "yt-dlp.exe")
                cur = self._probe_ytdlp(path) if os.path.isfile(path) else None
                latest = self._latest_ytdlp_version()
            elif kind == "ffmpeg":
                path = os.path.join(BIN_DIR, "ffmpeg.exe")
                cur = self._probe_ffmpeg(path) if os.path.isfile(path) else None
                latest = self._latest_ffmpeg_version()
            else:
                path = os.path.join(BIN_DIR, "qjs.exe")
                cur = self._probe_qjs(path) if os.path.isfile(path) else None
                latest = self._latest_qjs_version()
        except Exception as ex:
            self.q.put(("tool_checked", (kind, None, None, str(ex))))
            return
        if not latest:
            self.q.put(("tool_checked", (kind, None, cur, "网络异常，无法获取最新版本")))
            return
        newer = (cur is None) or (not _ver_parts(cur, 3)) or _ver_newer(latest, cur, limit=3)
        self.q.put(("tool_checked", (kind, latest, cur, "" if newer else "latest")))

    def _handle_tool_checked(self, payload):
        kind, latest, cur, state = payload
        name = self._kind_name(kind)
        parent = self._tools_ui[0] if self._tools_ui else self
        if not latest:
            self._tool_notice(kind, "检查失败：%s" % (state or "未知原因"), "err")
            self._log("检查 %s 最新版本失败：%s" % (name, state or "未知原因"), "err")
            if not self.smoke:
                messagebox.showwarning("检查失败",
                                       "无法获取 %s 的最新版本号：\n\n%s\n\n"
                                       "请检查网络或代理后重试。" % (name, state or ""),
                                       parent=parent)
            return
        if state == "latest":
            self._tool_notice(kind, "✓ 已经是最新版 %s，无需更新" % (cur or ""), "ok")
            self._log("%s 已经是最新版（%s），无需更新" % (name, cur or "最新"), "ok")
            if not self.smoke:
                messagebox.showinfo("已经是最新版",
                                    "%s 已经是最新版（%s），无需重复下载。"
                                    % (name, cur or "最新"), parent=parent)
            return
        self._tool_notice(kind, "发现新版 %s，开始下载…" % latest, "info")
        self._log("%s 有新版本 %s（当前 %s），开始下载" %
                  (name, latest, cur or "未安装"), "warn")
        self._start_install(kind, auto=False)

    # ---------------- 下载 / 安装
    def _download_file(self, url, dest, kind="", label=""):
        """带实时进度回调的下载：进度写进顶部进度条。"""
        tmp = dest + ".part"
        req = urllib.request.Request(url, headers=UA)
        name = label or ("yt-dlp" if kind == "ytdlp" else "ffmpeg")
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            got, t0, last = 0, time.time(), 0.0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                got += len(chunk)
                now = time.time()
                if now - last > 0.4:
                    dt = max(0.001, now - t0)
                    pct = (got * 100.0 / total) if total else 0.0
                    self.q.put(("inst_prog", (kind, pct, got, total, got / dt)))
                    last = now
        os.replace(tmp, dest)

    # ---------------- 关闭
    def _on_close(self):
        active = [t for t in self.tasks if t.state in ("running", "post")]
        if active:
            if not messagebox.askyesno("确认退出",
                                       "还有 %d 个任务正在下载，退出会中断它们。\n确定退出？"
                                       % len(active)):
                return
            for t in active:
                t.cancel_flag = True
                p = t.proc
                if p and p.poll() is None:
                    try:
                        subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                                       creationflags=CREATE_NO_WINDOW,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    except Exception:
                        pass
        self._closing = True
        self._save_settings()
        try:
            self.destroy()
        except Exception:
            pass


def _console_download(url, dest, label, tries=3):
    for i in range(1, tries + 1):
        try:
            _console_download_once(url, dest, label)
            return
        except Exception as ex:
            if i == tries:
                raise
            sys.stdout.write("\n  第 %d 次失败（%s），2 秒后重试…\n" % (i, ex))
            time.sleep(2)


def _console_download_once(url, dest, label):
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if total:
                sys.stdout.write("\r  %s %5.1f%%  %s / %s   " %
                                 (label, got * 100.0 / total,
                                  human_size(got), human_size(total)))
            else:
                sys.stdout.write("\r  %s %s   " % (label, human_size(got)))
            sys.stdout.flush()
    sys.stdout.write("\n")
    os.replace(tmp, dest)


def prepare_deps():
    """命令行预下载 yt-dlp / ffmpeg / JS 运行时到 bin\\，供打包脚本准备绿色文件夹。"""
    os.makedirs(BIN_DIR, exist_ok=True)
    yt = os.path.join(BIN_DIR, "yt-dlp.exe")
    if os.path.isfile(yt):
        print("[1/3] yt-dlp 已存在，跳过：%s" % yt)
    else:
        print("[1/3] 下载 yt-dlp（最新版）…")
        ok = False
        last = None
        for url in YTDLP_URLS:
            try:
                _console_download(url, yt, "yt-dlp")
                ok = True
                break
            except Exception as ex:
                last = ex
                print("  下载源失败：%s" % ex)
        if not ok:
            print("  yt-dlp 下载失败：%s" % last)

    ff = os.path.join(BIN_DIR, "ffmpeg.exe")
    if os.path.isfile(ff):
        print("[2/3] ffmpeg 已存在，跳过：%s" % ff)
    else:
        print("[2/3] 下载 ffmpeg（约 110MB）…")
        zpath = os.path.join(BIN_DIR, "_ffmpeg.zip")
        last = None
        for url in FFMPEG_URLS:
            try:
                _console_download(url, zpath, "ffmpeg")
                with zipfile.ZipFile(zpath) as z:
                    for info in z.infolist():
                        base = os.path.basename(info.filename)
                        if base in ("ffmpeg.exe", "ffprobe.exe"):
                            with z.open(info) as src, \
                                    open(os.path.join(BIN_DIR, base), "wb") as dst:
                                shutil.copyfileobj(src, dst)
                os.remove(zpath)
                break
            except Exception as ex:
                last = ex
                print("  下载源失败：%s" % ex)
        if not os.path.isfile(ff):
            print("  ffmpeg 下载失败：%s" % last)

    qjs = os.path.join(BIN_DIR, "qjs.exe")
    if os.path.isfile(qjs):
        print("[3/3] JS 运行时已存在，跳过：%s" % qjs)
    else:
        print("[3/3] 下载 JS 运行时 QuickJS（约 2MB）…")
        last = None
        for url in qjs_download_urls():
            try:
                _console_download(url, qjs, "QuickJS")
                break
            except Exception as ex:
                last = ex
                print("  下载源失败：%s" % ex)
        if not os.path.isfile(qjs):
            print("  QuickJS 下载失败：%s" % last)

    missing = [n for n in ("yt-dlp.exe", "ffmpeg.exe", "qjs.exe")
               if not os.path.isfile(os.path.join(BIN_DIR, n))]
    if missing:
        print("未就绪：%s（程序首次启动时会自动下载）" % "、".join(missing))
        return 1
    print("依赖已就绪：%s" % BIN_DIR)
    return 0


def main():
    if "--prepare" in sys.argv:
        return prepare_deps()
    app = App()
    if app.smoke:
        delay = 2000
        for a in sys.argv[1:]:
            if a.startswith("--smoke="):
                try:
                    delay = int(a.split("=", 1)[1])
                except Exception:
                    pass
        app.after(delay, app.destroy)
    app.mainloop()


if __name__ == "__main__":
    main()
