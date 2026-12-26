# -*- coding: utf-8 -*-
"""本地影院播放器 —— 极简本地 HTTP 服务（默认仅监听 127.0.0.1，可在 config.json 用 host 修改）
用法： python server.py            默认媒体目录 E:\\videos，端口 8765
       python server.py D:\\movies 8090
提供：
  /            播放器页面 index.html
  /api/list    JSON 剧集列表
  /video/<相对路径>  支持 Range 的 mp4 流式播放（可拖动进度条）
"""
import bisect
import hashlib
import http.server
import json
import os
import re
import socket
import socketserver
import struct
import sys
import threading
import urllib.parse
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(HERE, "config.json")
COVERS = os.path.join(HERE, "covers")
MANUAL_COVERS = os.path.join(HERE, "封面")
DEFAULT_ROOTS = [r"E:\videos"]
VIDEO_EXT = (".mp4", ".m4v", ".webm")
CHUNK = 256 * 1024


def poster_name(series, first_path, ep, t, mode):
    key = f"{series}|{first_path}|{ep}|{t}|{mode}"
    return hashlib.md5(key.encode("utf-8")).hexdigest() + ".jpg"


def load_raw_config():
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8-sig") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


def load_config():
    """读取同目录 config.json（每次请求都现读，改完配置刷新页面即生效，不必重启）
    格式： {"roots": ["E:\\\\videos", "F:\\\\电影"], "port": 8765}
    也兼容中文键名 {"媒体目录": [...], "端口": 8765}
    """
    roots, port = list(DEFAULT_ROOTS), 8765
    try:
        cfg = load_raw_config()
        r = cfg.get("roots") or cfg.get("媒体目录")
        if isinstance(r, str):
            r = [r]
        if isinstance(r, list):
            rr = [os.path.expandvars(x) for x in r if isinstance(x, str) and x.strip()]
            if rr:
                roots = rr
        p = cfg.get("port") or cfg.get("端口")
        if p:
            port = int(p)
    except Exception:
        pass
    return roots, port


def load_host():
    """读取监听地址：config.json 的 "host"（或 "监听地址"），默认 127.0.0.1
    填 0.0.0.0 表示监听所有网卡，同一局域网的手机/其他电脑也能访问。"""
    host = "127.0.0.1"
    try:
        cfg = load_raw_config()
        h = cfg.get("host") or cfg.get("监听地址")
        if isinstance(h, str) and h.strip():
            host = h.strip()
    except Exception:
        pass
    return host


def list_media(roots=None):
    if roots is None:
        roots, _ = load_config()
    items = []
    for ri, root in enumerate(roots):
        if not root or not os.path.isdir(root):
            continue
        base = os.path.realpath(root)
        for dirpath, dirs, files in os.walk(base):
            for fn in files:
                if not fn.lower().endswith(VIDEO_EXT):
                    continue
                full = os.path.join(dirpath, fn)
                rel = os.path.relpath(full, base).replace("\\", "/")
                m = re.search(r"第\s*(\d+)\s*集", fn)
                ep = int(m.group(1)) if m else 0
                # 剧集 = 该路径下的一级文件夹名；直接放在根目录的归到根目录名
                dir_rel = os.path.relpath(dirpath, base).replace("\\", "/")
                parts = [p for p in dir_rel.split("/") if p not in ("", ".")]
                series = parts[0] if parts else os.path.basename(base) or "未分类"
                # 特例：《小埋R》文件夹里混了一集第一季（文件名不带 R），归回第一季
                if "小埋R" in series and "小埋" in fn and "小埋R" not in fn:
                    series = series.replace("小埋R", "小埋")
                items.append({
                    "path": f"{ri}/{rel}",
                    "title": os.path.splitext(fn)[0],
                    "series": series,
                    "ep": ep,
                    "size": os.path.getsize(full),
                })
    items.sort(key=lambda x: (x["series"], x["ep"], x["title"]))
    # 封面优先级：界面里手动设的/ config "封面时间" > 封面 文件夹里的手放图片 > 缓存截图（默认 or 上次观看位置）
    ov = poster_overrides()
    idx = read_index()
    by_series = {}
    for it in items:
        by_series.setdefault(it["series"], []).append(it)
    for s, its in by_series.items():
        hint = ov.get(s)
        manual = "" if hint else manual_poster(s)
        ent = idx.get(s) if isinstance(idx.get(s), dict) else {}
        f = os.path.basename(str(ent.get("file") or ""))
        cached = "/covers/" + f if re.fullmatch(r"[0-9a-f]{32}\.jpg", f) and os.path.isfile(os.path.join(COVERS, f)) else ""
        if hint:
            poster, manual_flag = cached, False
        elif manual:
            poster, manual_flag = manual, True
        else:
            poster, manual_flag = cached, False
        for it in its:
            it["poster"] = poster
            it["override_ep"], it["override_t"] = (int(hint[0]), float(hint[1])) if hint else (0, 0.0)
            it["cached_ep"] = int(ent.get("ep") or 0)
            it["cached_t"] = float(ent.get("t") or 0)
            it["cached_mode"] = str(ent.get("mode") or "")
            it["poster_manual"] = manual_flag
    return items


OVERRIDES_FILE = os.path.join(COVERS, "overrides.json")
INDEX_FILE = os.path.join(COVERS, "index.json")
SETTINGS_FILE = os.path.join(COVERS, "settings.json")


def get_preview_time():
    """首页统一设置的预览时间（秒）；0 = 用内置默认规则（第一集约 12% 处）"""
    try:
        v = float(_read_json(SETTINGS_FILE).get("preview_time") or 0)
        return v if 0 < v <= 7200 else 0.0
    except Exception:
        return 0.0


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def read_index():
    return _read_json(INDEX_FILE)


def ui_overrides():
    out = {}
    for s, v in _read_json(OVERRIDES_FILE).items():
        try:
            if isinstance(v, dict) and float(v.get("t") or 0) > 0:
                out[s] = (int(v.get("ep") or 1), float(v.get("t")))
        except Exception:
            pass
    return out


def poster_overrides():
    """显式指定封面时间：config.json "封面时间" 打底，界面里设置的 covers\\overrides.json 覆盖它
    返回 {剧名: (集数, 秒)}"""
    out = {}
    raw = load_raw_config()
    mp = raw.get("poster_times") or raw.get("封面时间")
    if isinstance(mp, dict):
        for s, v in mp.items():
            try:
                if isinstance(v, dict):
                    ep = int(v.get("ep") or v.get("集") or 1)
                    t = parse_time(v.get("time") if v.get("time") is not None else v.get("时间"))
                else:
                    ep, t = 1, parse_time(v)
                if t is not None and t > 0:
                    out[s] = (ep, float(t))
            except Exception:
                pass
    out.update(ui_overrides())
    return out


def parse_time(v):
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s:
        return 0.0
    parts = s.split(":")
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    return sec


def manual_poster(series):
    """手动封面：把任意图片命名为 <剧名>.jpg/png 放进同目录的 封面 文件夹即可"""
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        fp = os.path.join(MANUAL_COVERS, series + ext)
        if os.path.isfile(fp):
            return "/covers/manual/" + urllib.parse.quote(series + ext)
    return ""


# ---------------------------------------------------------------------------
# 修复「网页下载插件拼接 MP4」的时长元数据错位：
# 这类文件把每段视/音频各塞进一个 mdat，采样表 stts 是全片时长，
# 但编辑列表 elst 的 segment_duration（以及 mdhd/mvhd 的 duration）
# 只写了第一段的 13.2 秒 —— 浏览器信 elst，播完 13 秒就认为全片结束；
# VLC 不看 elst，所以能整集播。这里在吐数据时把这几处字段原地改对
# （只改数值、不改长度，文件本身不动）。
# ---------------------------------------------------------------------------
_fix_cache = {}


def compute_duration_patches(path):
    st = os.stat(path)
    key = (path, st.st_mtime_ns, st.st_size)
    if key in _fix_cache:
        return _fix_cache[key]
    patches = []
    try:
        with open(path, "rb") as f:
            head = f.read(4 * 1024 * 1024)
        # 找 moov
        pos, moov_pos, moov_size = 0, None, 0
        while pos + 8 <= len(head):
            size, typ = struct.unpack(">I4s", head[pos:pos + 8])
            if size == 1:
                size = struct.unpack(">Q", head[pos + 8:pos + 16])[0]
            if typ == b"moov":
                moov_pos, moov_size = pos, size
                break
            if size < 8:
                break
            pos += size
        if moov_pos is None or moov_pos + moov_size > len(head):
            _fix_cache[key] = patches
            return patches
        moov_end = moov_pos + moov_size

        def find_box(buf, typ, start, end):
            i = buf.find(typ, start, end)
            return i - 4 if i > 0 else None

        # mvhd
        m = find_box(head, b"mvhd", moov_pos + 8, moov_end)
        if m is None:
            _fix_cache[key] = patches
            return patches
        mv = head[m + 8]
        if mv == 1:
            movie_ts = struct.unpack(">I", head[m + 28:m + 32])[0]
            mvhd_dur_off, mvhd_dur_fmt = m + 32, ">Q"
        else:
            movie_ts = struct.unpack(">I", head[m + 20:m + 24])[0]
            mvhd_dur_off, mvhd_dur_fmt = m + 24, ">I"
        mvhd_dur = struct.unpack(mvhd_dur_fmt, head[mvhd_dur_off:mvhd_dur_off + struct.calcsize(mvhd_dur_fmt)])[0]

        track_ends = []
        bad = False
        pos = moov_pos + 8
        while pos + 8 <= moov_end:
            size, typ = struct.unpack(">I4s", head[pos:pos + 8])
            if size < 8:
                break
            if typ == b"trak":
                ts_end = pos + size
                mh = find_box(head, b"mdhd", pos + 8, ts_end)
                if mh is not None:
                    v = head[mh + 8]
                    if v == 1:
                        md_ts = struct.unpack(">I", head[mh + 28:mh + 32])[0]
                        md_dur_off, md_dur_fmt = mh + 32, ">Q"
                    else:
                        md_ts = struct.unpack(">I", head[mh + 20:mh + 24])[0]
                        md_dur_off, md_dur_fmt = mh + 24, ">I"
                    stts = find_box(head, b"stts", pos + 8, ts_end)
                    total = 0
                    if stts is not None:
                        n = struct.unpack(">I", head[stts + 12:stts + 16])[0]
                        q = stts + 16
                        for i in range(n):
                            c, d = struct.unpack(">II", head[q + 8 * i:q + 8 * i + 8])
                            total += c * d
                    if md_ts > 0 and total > 0:
                        # mdhd duration 改对
                        if struct.unpack(md_dur_fmt, head[md_dur_off:md_dur_off + struct.calcsize(md_dur_fmt)])[0] != total:
                            patches.append((md_dur_off, struct.pack(md_dur_fmt, total)))
                        # elst
                        el = find_box(head, b"elst", pos + 8, ts_end)
                        presented = 0
                        if el is not None:
                            v = head[el + 8]
                            cnt = struct.unpack(">I", head[el + 12:el + 16])[0]
                            q = el + 16
                            for i in range(cnt):
                                if v == 1:
                                    sd, mt = struct.unpack(">Qq", head[q:q + 16])
                                    eoff, eoff2, esz = q, q + 8, 20
                                else:
                                    sd, mt = struct.unpack(">Ii", head[q:q + 8])
                                    eoff, eoff2, esz = q, q + 4, 12
                                if mt == -1:
                                    presented += sd          # 空编辑，保留
                                else:
                                    want = total - mt        # 媒体时长（媒体时标）
                                    want_mv = int(round(want * movie_ts / md_ts))
                                    if abs(sd - want_mv) > movie_ts:   # 差 1 秒以上才改
                                        bad = True
                                        patches.append((eoff, struct.pack(">Q" if v == 1 else ">I", want_mv)))
                                        sd = want_mv
                                    presented += sd
                                q += esz
                        else:
                            presented = int(round(total * movie_ts / md_ts))
                        track_ends.append(presented)
            pos += size
        if bad and track_ends:
            new_mv = max(track_ends)
            if new_mv > mvhd_dur:
                patches.append((mvhd_dur_off, struct.pack(mvhd_dur_fmt, new_mv)))
    except Exception:
        patches = []
    _fix_cache[key] = patches
    return patches


def apply_patches(buf, base, patches):
    if not patches:
        return buf
    ba = None
    for off, data in patches:
        s = max(off, base)
        e = min(off + len(data), base + len(buf))
        if s < e:
            if ba is None:
                ba = bytearray(buf)
            ba[s - base:e - base] = data[s - off:e - off]
    return bytes(ba) if ba is not None else buf


# ---------------------------------------------------------------------------
# 流式播放优化：这类视频由很多个零碎的顶层 mdat 盒拼成，Chrome/手机浏览器遇到
# 206 Range 会按块并发预取、等整集下完才起播。首次播放时把它们重封装成一个
# 完整 mdat（并顺手写入时长修正），缓存到 stream_cache 目录，之后直接流式播放。
# ---------------------------------------------------------------------------
STREAM_CACHE = os.path.join(HERE, "stream_cache")
_stream_lock = threading.Lock()
MAX_STREAM_CACHE_MB = 6000


def _top_boxes(f, size):
    boxes = []
    pos = 0
    while pos + 8 <= size:
        f.seek(pos)
        h = f.read(16)
        if len(h) < 8:
            break
        sz, typ = struct.unpack(">I4s", h[:8])
        hdr = 8
        if sz == 1:
            if len(h) < 16:
                break
            sz = struct.unpack(">Q", h[8:16])[0]
            hdr = 16
        elif sz == 0:
            sz = size - pos
        if sz < 8:
            break
        boxes.append((typ, pos, sz, hdr))
        pos += sz
    return boxes


def is_multi_mdat(path):
    """顶层有多个 mdat 盒子才需要重封装"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            n = 0
            pos = 0
            while pos + 8 <= size:
                f.seek(pos)
                h = f.read(16)
                if len(h) < 8:
                    break
                sz, typ = struct.unpack(">I4s", h[:8])
                hdr = 8
                if sz == 1:
                    if len(h) < 16:
                        break
                    sz = struct.unpack(">Q", h[8:16])[0]
                    hdr = 16
                elif sz == 0:
                    sz = size - pos
                if sz < 8:
                    break
                if typ == b"mdat":
                    n += 1
                    if n >= 2:
                        return True
                pos += sz
    except Exception:
        pass
    return False


def _rewrite_chunk_offsets(buf, start, end, mapper):
    """递归改写 moov 里所有 stco/co64 的 chunk 偏移"""
    i = start
    while i + 8 <= end:
        sz, typ = struct.unpack(">I4s", buf[i:i + 8])
        if sz < 8 or i + sz > end:
            break
        if typ in (b"trak", b"mdia", b"minf", b"stbl"):
            _rewrite_chunk_offsets(buf, i + 8, i + sz, mapper)
        elif typ == b"stco":
            cnt = struct.unpack(">I", buf[i + 12:i + 16])[0]
            for k in range(cnt):
                p = i + 16 + k * 4
                o = struct.unpack(">I", buf[p:p + 4])[0]
                no = mapper(o)
                if no is None:
                    raise ValueError("unmapped chunk offset")
                struct.pack_into(">I", buf, p, no)
        elif typ == b"co64":
            cnt = struct.unpack(">I", buf[i + 12:i + 16])[0]
            for k in range(cnt):
                p = i + 16 + k * 8
                o = struct.unpack(">Q", buf[p:p + 8])[0]
                no = mapper(o)
                if no is None:
                    raise ValueError("unmapped chunk offset")
                struct.pack_into(">Q", buf, p, no)
        i += sz


def _build_stream_file(src, dst):
    size = os.path.getsize(src)
    with open(src, "rb") as f:
        boxes = _top_boxes(f, size)
        ftyp = next((b for b in boxes if b[0] == b"ftyp"), None)
        moov = next((b for b in boxes if b[0] == b"moov"), None)
        mdats = [b for b in boxes if b[0] == b"mdat"]
        if not mdats or moov is None or len(mdats) < 2:
            return False
        f.seek(ftyp[1]); ftyp_data = f.read(ftyp[2]) if ftyp else struct.pack(">I4s", 8, b"ftyp")
        f.seek(moov[1]); moov_data = bytearray(f.read(moov[2]))

    # 先把时长修正直接写进 moov（原补丁偏移是相对原文件绝对位置）
    patches = compute_duration_patches(src)
    if patches:
        fixed = apply_patches(bytes(moov_data), moov[1], patches)
        moov_data = bytearray(fixed)

    old_pay = [b[1] + b[3] for b in mdats]
    new_data_start = len(ftyp_data) + len(moov_data) + 8
    new_pay = []
    acc = new_data_start
    for b in mdats:
        new_pay.append(acc)
        acc += b[2] - b[3]
    total_payload = acc - new_data_start

    def mapper(o):
        i = bisect.bisect_right(old_pay, o) - 1
        if i < 0:
            return None
        b = mdats[i]
        if o < b[1] + b[2]:
            return new_pay[i] + (o - old_pay[i])
        return None

    _rewrite_chunk_offsets(moov_data, moov[3], len(moov_data), mapper)

    os.makedirs(STREAM_CACHE, exist_ok=True)
    tmp = dst + ".tmp"
    try:
        with open(tmp, "wb") as out:
            out.write(ftyp_data)
            out.write(moov_data)
            if total_payload + 8 >= 2 ** 32:
                raise ValueError("file too large for 32-bit mdat")
            out.write(struct.pack(">I4s", total_payload + 8, b"mdat"))
            with open(src, "rb") as f:
                for b in mdats:
                    f.seek(b[1] + b[3])
                    left = b[2] - b[3]
                    while left > 0:
                        d = f.read(min(4 * 1024 * 1024, left))
                        if not d:
                            break
                        out.write(d)
                        left -= len(d)
        os.replace(tmp, dst)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass

    # 超上限时按最近访问时间清理旧缓存
    try:
        limit = MAX_STREAM_CACHE_MB * 1024 * 1024
        files = [os.path.join(STREAM_CACHE, n) for n in os.listdir(STREAM_CACHE) if n.endswith(".mp4") and n != os.path.basename(dst)]
        total = sum(os.path.getsize(p) for p in files if os.path.isfile(p)) + os.path.getsize(dst)
        if total > limit:
            files.sort(key=lambda p: os.path.getatime(p) if os.path.isfile(p) else 0)
            for p in files:
                if total <= limit:
                    break
                try:
                    total -= os.path.getsize(p)
                    os.remove(p)
                except OSError:
                    pass
    except Exception:
        pass
    return True


def ensure_stream_file(full):
    """返回实际用于推流的文件：普通文件返回自身；多 mdat 文件返回重封装后的缓存文件"""
    if not is_multi_mdat(full):
        return full
    st = os.stat(full)
    key = hashlib.md5(f"{full.lower()}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()
    dst = os.path.join(STREAM_CACHE, key + ".mp4")
    if os.path.isfile(dst):
        try:
            os.utime(dst, None)
        except OSError:
            pass
        return dst
    with _stream_lock:
        if os.path.isfile(dst):
            return dst
        try:
            ok = _build_stream_file(full, dst)
        except Exception:
            ok = False
        return dst if ok and os.path.isfile(dst) else full


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="text/plain; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        # 手机浏览器常先用 HEAD 探测大小/是否支持 Range，没有它会误判成不支持流式
        return self.do_GET()

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path in ("/favicon.ico", "/favicon.png"):
            fp = os.path.join(HERE, path.lstrip("/"))
            if os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "image/x-icon" if path.endswith(".ico") else "image/png")
            return self._send(204)
        if path == "/api/list":
            roots, _ = load_config()
            data = {"root": "  ;  ".join(roots), "roots": roots, "items": list_media(roots),
                    "preview_time": get_preview_time()}
            return self._send(200, json.dumps(data, ensure_ascii=False),
                              "application/json; charset=utf-8")
        if path.startswith("/video/"):
            rel = urllib.parse.unquote(path[len("/video/"):])
            return self._stream(rel)
        if path.startswith("/covers/manual/"):
            name = os.path.basename(urllib.parse.unquote(path[len("/covers/manual/"):]))
            fp = os.path.join(MANUAL_COVERS, name)
            ext = os.path.splitext(name)[1].lower()
            mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(ext)
            if mime and os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), mime)
            return self._send(404, "not found")
        if path.startswith("/covers/"):
            name = os.path.basename(urllib.parse.unquote(path[len("/covers/"):]))
            fp = os.path.join(COVERS, name)
            if re.fullmatch(r"[0-9a-f]{32}\.jpg", name) and os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), "image/jpeg")
            return self._send(404, "not found")
        # 同目录静态文件（调试用）
        cand = os.path.realpath(os.path.join(HERE, path.lstrip("/")))
        if cand.startswith(os.path.realpath(HERE)) and os.path.isfile(cand) and os.path.splitext(cand)[1].lower() in (".html", ".js", ".css"):
            ctype = "text/html; charset=utf-8" if cand.endswith(".html") else "text/plain; charset=utf-8"
            with open(cand, "rb") as f:
                return self._send(200, f.read(), ctype)
        self._send(404, "not found")

    def do_POST(self):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/api/poster_override":
            return self._post_override(parsed)
        if parsed.path == "/api/preview_time":
            return self._post_preview_time()
        if parsed.path != "/api/poster":
            return self._send(404, "not found")
        # 浏览器截取某一帧后传上来当该剧封面
        qs = urllib.parse.parse_qs(parsed.query)
        series = (qs.get("series") or [""])[0]
        first = (qs.get("first") or [""])[0]
        if not series or not first:
            return self._send(400, "bad request")
        try:
            ep = int((qs.get("ep") or ["1"])[0])
            t = float((qs.get("t") or ["0"])[0])
        except ValueError:
            return self._send(400, "bad ep/t")
        mode = (qs.get("mode") or ["default"])[0]
        if mode not in ("default", "last", "custom", "global"):
            mode = "default"
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 3 * 1024 * 1024:
            return self._send(400, "bad size")
        data = self.rfile.read(n)
        if not data.startswith(b"\xff\xd8"):  # 只接收 JPEG
            return self._send(400, "not jpeg")
        os.makedirs(COVERS, exist_ok=True)
        name = poster_name(series, first, ep, round(t, 1), mode)
        with open(os.path.join(COVERS, name), "wb") as f:
            f.write(data)
        idx = read_index()
        old = idx.get(series) if isinstance(idx.get(series), dict) else {}
        old_f = os.path.basename(str(old.get("file") or ""))
        if old_f and old_f != name:
            try:
                os.remove(os.path.join(COVERS, old_f))
            except OSError:
                pass
        idx[series] = {"file": name, "ep": ep, "t": round(t, 1), "mode": mode, "first": first}
        _write_json(INDEX_FILE, idx)
        return self._send(200, json.dumps({"ok": True, "poster": "/covers/" + name}),
                          "application/json; charset=utf-8")

    def _post_preview_time(self):
        # 首页统一设置“所有剧集都按第 N 秒截预览图”
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 65536:
            return self._send(400, "bad size")
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            t = float(body.get("time") or 0)
        except Exception:
            return self._send(400, "bad json")
        if t < 0 or t > 7200:
            return self._send(400, "bad time")
        st = _read_json(SETTINGS_FILE)
        st["preview_time"] = round(t, 1)
        _write_json(SETTINGS_FILE, st)
        return self._send(200, json.dumps({"ok": True, "preview_time": get_preview_time()}),
                          "application/json; charset=utf-8")

    def _post_override(self, parsed):
        # 界面里“设为封面 / 恢复默认”：写 covers/overrides.json，并清掉该剧旧缓存让它重新截
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n <= 0 or n > 1024 * 1024:
            return self._send(400, "bad size")
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return self._send(400, "bad json")
        series = body.get("series")
        if not isinstance(series, str) or not series:
            return self._send(400, "bad series")
        ovs = _read_json(OVERRIDES_FILE)
        if body.get("reset"):
            ovs.pop(series, None)
        else:
            try:
                ep = int(body.get("ep") or 1)
                t = float(body.get("t") or 0)
            except (TypeError, ValueError):
                return self._send(400, "bad ep/t")
            if t <= 0:
                return self._send(400, "bad t")
            ovs[series] = {"ep": ep, "t": t}
        _write_json(OVERRIDES_FILE, ovs)
        idx = read_index()
        old = idx.pop(series, None)
        if isinstance(old, dict):
            old_f = os.path.basename(str(old.get("file") or ""))
            if old_f:
                try:
                    os.remove(os.path.join(COVERS, old_f))
                except OSError:
                    pass
            _write_json(INDEX_FILE, idx)
        return self._send(200, json.dumps({"ok": True}), "application/json; charset=utf-8")

    # rel 形如 "0/《干物妹！小埋国语版》/xxx.mp4"：首段是 config.json 里 roots 的序号
    def _stream(self, rel):
        roots, _ = load_config()
        parts = rel.split("/", 1)
        try:
            ri = int(parts[0])
            sub = parts[1] if len(parts) > 1 else ""
            base = os.path.realpath(roots[ri])
        except Exception:
            return self._send(404, "not found")
        full = os.path.realpath(os.path.join(base, sub.replace("/", os.sep)))
        if not full.lower().startswith(base.lower() + os.sep) or not os.path.isfile(full):
            return self._send(404, "not found")
        stream_path = ensure_stream_file(full)
        size = os.path.getsize(stream_path)
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):  # bytes=-N 末尾 N 字节
                    start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            # 重封装后的缓存文件已经写入过时长修正，不再重复打补丁
            patches = [] if stream_path != full else compute_duration_patches(full)
            with open(stream_path, "rb") as f:
                f.seek(start)
                here = start
                left = length
                while left > 0:
                    chunk = f.read(min(CHUNK, left))
                    if not chunk:
                        break
                    if patches and here < 4 * 1024 * 1024:
                        chunk = apply_patches(chunk, here, patches)
                    self.wfile.write(chunk)
                    here += len(chunk)
                    left -= len(chunk)
        except (ConnectionError, BrokenPipeError):
            pass


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def instance_running(port, host="127.0.0.1"):
    """检查这个端口上是不是已经有一个本地影院服务在跑"""
    import urllib.request
    probe = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    try:
        with urllib.request.urlopen(f"http://{probe}:{port}/api/list", timeout=1.0) as r:
            head = r.read(200000)
            return b'"items"' in head
    except Exception:
        return False


def main():
    roots, port = load_config()
    host = load_host()
    # 仍支持命令行临时覆盖： python server.py D:\其他目录 9000
    if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
        roots = [sys.argv[1]]
    if len(sys.argv) > 2 and sys.argv[2].isdigit():
        port = int(sys.argv[2])
    # 已经在运行就不再起第二个，也不再新开浏览器标签，直接用已有页面即可
    if instance_running(port, host):
        print(f"本地影院已经在运行：http://127.0.0.1:{port}/")
        print("直接切到浏览器里已打开的那个页面刷新即可，本窗口可以关掉。")
        return
    srv = None
    for p in range(port, port + 20):
        try:
            srv = Server((host, p), Handler)
            PORT_REAL = p
            break
        except OSError:
            continue
    if srv is None:
        print(f"找不到可用端口（监听地址 {host}，从 {port} 起）"); return
    url = f"http://127.0.0.1:{PORT_REAL}/"
    print(f"本地影院已启动：{url}（监听 {host}:{PORT_REAL}）")
    if host in ("0.0.0.0", "::"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            lan_ip = s.getsockname()[0]
            s.close()
            print(f"局域网访问：http://{lan_ip}:{PORT_REAL}/")
        except Exception:
            pass
    print(f"媒体目录：{' ; '.join(roots)}（共 {len(list_media(roots))} 个视频）")
    print("关闭本窗口即停止服务。")
    if "--no-browser" not in sys.argv:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()