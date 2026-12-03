"""Giữ kín dữ liệu riêng khi repo công khai.
- Danh mục (mã, số cp, giá vốn): lấy từ secret POSITIONS_JSON. Không có → dùng config.json (chạy trên máy cá nhân).
- Trạng thái bot (state.enc): mã hoá bằng khoá suy ra từ secret TELEGRAM_TOKEN, người ngoài không đọc được.
  Không có token → dùng state.json thường như cũ."""
import base64, hashlib, json, os, pathlib

HERE = pathlib.Path(__file__).parent
STATE_ENC = HERE / "state.enc"


def load_positions(default):
    raw = os.getenv("POSITIONS_JSON", "").strip()
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception as e:
        print("POSITIONS_JSON sai định dạng:", e)
        return default


def _key():
    t = os.getenv("STATE_KEY", "").strip() or os.getenv("TELEGRAM_TOKEN", "").strip()
    return hashlib.sha256(b"radar-state:" + t.encode()).digest() if t else None


def _box():
    from nacl.secret import SecretBox
    return SecretBox(_key())


def load_state(plain_file):
    if _key() and STATE_ENC.exists():
        try:
            return json.loads(_box().decrypt(base64.b64decode(STATE_ENC.read_text().strip())))
        except Exception as e:
            print("Không mở được state.enc:", e)
    try:
        return json.loads(plain_file.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(s, plain_file):
    if _key():
        STATE_ENC.write_text(base64.b64encode(_box().encrypt(json.dumps(s, ensure_ascii=False).encode())).decode())
        if plain_file.exists():
            plain_file.unlink()  # bỏ bản không mã hoá
    else:
        plain_file.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
