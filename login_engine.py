# ═══════════════════════════════════════════════════════════════
# login_engine.py — WORKING LOGIN ENGINE
# ═══════════════════════════════════════════════════════════════

import asyncio, random, uuid, time, json
import httpx
from datetime import datetime
from google_play_scraper import app as play_scraper
from protobuf_decoder.protobuf_decoder import Parser
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from Pb2 import MajoRLoGinrEs_pb2, PorTs_pb2

DEFAULT_AES_KEY = b"4>!?DMF*4U+:T$.4"
DEFAULT_AES_IV  = b"tru1*eN!tIC.b}j~"
AES_KEY = DEFAULT_AES_KEY
AES_IV  = DEFAULT_AES_IV

REGION_LANG = {
    "BD": "bn", "IND": "hi", "PK": "ur", "SG": "en", "ID": "id",
    "ME": "ar", "VN": "vi", "TW": "zh", "CIS": "ru", "TH": "th",
    "EU": "en", "US": "en", "SAC": "es", "LK": "en", "BR": "pt",
}

DEFAULT_HEADERS = {
    'User-Agent': 'UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)',
    'Connection': 'Keep-Alive', 
    'Accept-Encoding': 'gzip',
    'Content-Type': 'application/x-www-form-urlencoded',
    'Expect': '100-continue', 
    'X-Unity-Version': '2018.4.12f1',
    'X-GA-SV': '1789535859', 
    'X-GA': 'v1 1', 
    'ReleaseVersion': 'OB56'
}


def _pb_varint(n):
    if n < 0: n = (1 << 64) + n
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n: b |= 0x80
        out.append(b)
        if not n: break
    return bytes(out)


def _pb_tag(f, w): return _pb_varint((f << 3) | w)


def _pb_field(f, v):
    if isinstance(v, bool): v = int(v)
    if isinstance(v, int): return _pb_tag(f, 0) + _pb_varint(v)
    if isinstance(v, str):
        d = v.encode('utf-8')
        return _pb_tag(f, 2) + _pb_varint(len(d)) + d
    if isinstance(v, (bytes, bytearray)):
        d = bytes(v)
        return _pb_tag(f, 2) + _pb_varint(len(d)) + d
    return b""


async def aes_encrypt(payload, key, iv):
    cipher = AES.new(key, AES.MODE_CBC, iv)
    return cipher.encrypt(pad(payload, AES.block_size))


def get_proto_field(d, key, default=None):
    if not d or not isinstance(d, dict): return default
    if key in d: return d[key].get('data', default)
    if str(key) in d: return d[str(key)].get('data', default)
    return default


async def parse_results(parsed_results):
    result_dict = {}
    for result in parsed_results:
        field_data = {"wire_type": result.wire_type}
        if result.wire_type in ("varint", "string", "bytes"):
            field_data["data"] = result.data
        elif result.wire_type == "length_delimited":
            if hasattr(result.data, "results"):
                field_data["data"] = await parse_results(result.data.results)
            elif isinstance(result.data, list):
                field_data["data"] = await parse_results(result.data)
            else:
                field_data["data"] = str(result.data)
        result_dict[str(result.field)] = field_data
    return result_dict


async def get_playstore_version():
    loop = asyncio.get_event_loop()
    try:
        res = await loop.run_in_executor(
            None, lambda: play_scraper('com.dts.freefireth', lang='hi', country='id'))
        return res.get("version", "1.135.1")
    except Exception:
        return "1.135.1"


async def version_config(client_http, region="IND"):
    app_version = await get_playstore_version()
    lang = REGION_LANG.get(region, "hi")
    api_url = (f"https://version.ggwhitehawk.com/live/ver.php?version={app_version}"
               f"&lang={lang}&device=android&channel=android&appstore=googleplay"
               f"&region={region}&whitelist_version=1.3.0&whitelist_sp_version=1.0.0")
    try:
        res = await client_http.get(api_url)
        data = res.json()
        return data.get("latest_release_version"), data.get("remote_version"), data.get("server_url")
    except Exception:
        return None


async def get_access_token(client_http, uid, password):
    url = "https://100067.connect.garena.com/oauth/guest/token/grant"
    hdrs = {
        "Host": "100067.connect.garena.com",
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 12; SM-G998B Build/SP1A.210812.016)",
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept-Encoding": "gzip, deflate, br", "Connection": "close"
    }
    data = {
        "uid": str(uid), "password": str(password), "response_type": "token",
        "client_type": "2",
        "client_secret": "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3",
        "client_id": "100067"
    }
    for _ in range(3):
        try:
            r = await client_http.post(url, headers=hdrs, data=data)
            if r.status_code == 200:
                rd = r.json()
                return rd.get("open_id"), rd.get("access_token"), rd.get("platform", 4)
        except Exception:
            pass
        await asyncio.sleep(0.5)
    return None


def _read_varint(buf, idx):
    res = 0
    shift = 0
    while True:
        b = buf[idx]
        idx += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            return res, idx
        shift += 7


def _merge_pb_fields(base_bytes, extra_fields):
    """Merge serialized protobuf bytes with extra field map in ascending tag order."""
    chunks = []
    idx = 0
    n = len(base_bytes)
    while idx < n:
        start = idx
        tag, idx = _read_varint(base_bytes, idx)
        field_num = tag >> 3
        wire_type = tag & 7
        if wire_type == 0:
            _, idx = _read_varint(base_bytes, idx)
        elif wire_type == 2:
            ln, idx = _read_varint(base_bytes, idx)
            idx += ln
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type} on field {field_num}")
        if field_num not in extra_fields:
            chunks.append((field_num, base_bytes[start:idx]))
    for field_num, value in extra_fields.items():
        chunks.append((field_num, _pb_field(field_num, value)))
    chunks.sort(key=lambda item: item[0])
    return b"".join(chunk for _, chunk in chunks)


_GGRE_BLOB = bytes.fromhex(
    "474752450101010083020000b1cf2464f73277d8018b00edd4a99f275769811e"
    "764f25381dc74e3063709b986a91d780f5bee95f40f0d289c7495145129874f1"
    "1be2c71c4648b17df45d6bd7979ce910c508af8a53756ab165cc9e23a3c1f0ea"
    "8f2266185a35cf4c06070e93e3405cbe5c431e838cdc05285d3c655d3bf854df"
    "3fb444df7cee0ba087d8906534adff4bfe023df55da1d33e0a8dab3bb2a90e32"
    "d90568e9ca1a50d7b25e60ea7c135ab31c6e6bb96d19e97d2ed17c5e6f4a0d13"
    "910a209d8ecfa722ef48ae29bc32f5c9630c8dbccd9cd1d749f372da4b2f1179"
    "ea335041459b44283a564b10cc9474e37f3a13faa798ae05045b8ebca5e98ee7"
    "96b4a66c9598b916924f045ef1648f62a66245e6d880842b1deb56e3117bc138"
    "9bc9b84215ab640bcd7738300b087c847cc363641d8c9912645d6ba9a83555fd"
    "5d426172bb315871f271769d56f9e5e3bfffcbdcb8ef874367b85df8b94015c3"
    "4da54a8a644f4927be87c50c42fd1cf9b94abf91c68675733d0f61a5b12cc77b"
    "f3dbcf7b84d4cee7f1b86942378a1de48708d674f5306c0fce4d7e6519927efd"
    "207430ace2e454bf92d40d75ff5228c54523453339d051c751d839ba634f86c4"
    "22586945a65118435bace6f6665470ee89aec2c542fab405543545fc34a14217"
    "88216390195737a11e6866cc7feb7f0d2f0ec4a4f13bf07bc569c9137ed2a110"
    "41d60dc5b8d60c53c18696056224acaa5c512ea1252271d22095d880d91d4959"
    "e04e1cb29e05bd807e66e6b35082e25a336e0b093b71e5de980a74ec062e32aa"
    "b90898210ee35c5bcb20e4b43e735c29e4ba84629f33d1b04d5249876647269e"
    "9bb340bc32a032dc8c4869a7747aa1644554a3777a4616c23753c59cb2f44ea4"
    "f91b30119108604e72fd1920c1639a50066bacc882351ce9369f089934d118dd"
    "a1b1625cbc2c09515509dbf1ba5d2b5c23d274a9323dba"
)


async def build_majorlogin_payload(open_id, access_token, platform, client_version):
    try:
        from Pb2 import MajoRLoGinrEq_pb2 as ML
        plat_int = int(platform) if platform is not None else 4
        plat_str = str(plat_int)
        proto = ML.MajorLogin()
        proto.event_time = str(datetime.now())[:-7]
        proto.game_name = "free fire"
        proto.platform_id = 1
        proto.client_version = str(client_version or "1.135.4")
        proto.client_version_code = "2019121489"
        proto.system_software = "Android OS 9 / API-28 (TP1A.220624.014/S908EXXS2BWA2)"
        proto.system_hardware = "Handheld"
        proto.device_type = "Handheld"
        proto.screen_width = 1334
        proto.screen_height = 750
        proto.screen_dpi = "240"
        proto.processor_details = "ARMv7 VFPv3 NEON | 2000 | 4"
        proto.memory = 3940
        proto.gpu_renderer = "Adreno (TM) 540"
        proto.gpu_version = "OpenGL ES 3.2 (4.5.0 NVIDIA 621.24)"
        proto.unique_device_id = f"Google|{str(uuid.uuid4())}"
        proto.client_ip = f"{random.randint(103,223)}.{random.randint(10,250)}.{random.randint(10,250)}.{random.randint(10,250)}"
        proto.language = "en"
        proto.open_id = str(open_id)
        proto.open_id_type = plat_str
        proto.login_open_id_type = plat_int
        proto.access_token = str(access_token)
        proto.login_by = 1
        proto.platform_sdk_id = 1
        proto.origin_platform_type = plat_str
        proto.primary_platform_type = plat_str
        proto.reg_avatar = 1
        proto.channel_type = 3
        proto.telecom_operator = "Chunghwa"
        proto.network_operator_a = "Chunghwa"
        proto.network_type = "WIFI"
        proto.network_type_a = "WIFI"
        proto.cpu_type = 1
        proto.cpu_architecture = "32"
        proto.graphics_api = "OpenGLES2"
        proto.supported_astc_bitset = 4095
        proto.client_using_version = "7428b253defc164018c604a1ebbfebdf"
        proto.loading_time = 4752
        proto.release_channel = "android"
        proto.extra_info = "KqsHT6XW5JyuITCvJwtqhmWuOKE5oKTIedJHqhDev//VLCh26lCepjmyLxGe1ejqtCjhSK8I2kt3fjI7nL+lgVHhVhw="
        proto.android_engine_init_flag = 21111207
        proto.if_push = 1
        proto.is_vpn = 0
        proto.external_storage_total = 128886
        proto.external_storage_available = 112278
        proto.internal_storage_total = 7998
        proto.internal_storage_available = 5785
        proto.game_disk_storage_total = 128886
        proto.game_disk_storage_available = 118848
        proto.external_sdcard_total_storage = 128886
        proto.external_sdcard_avail_storage = 118848
        proto.library_path = "/data/app/com.dts.freefireth-lbKufprE8wlHRL0Ax4dn_A==/lib/arm"
        proto.library_token = "2005116b63d621a3d42d55a46afff998|/data/app/com.dts.freefireth-lbKufprE8wlHRL0Ax4dn_A==/base.apk"
        base_payload = proto.SerializeToString()
        extra_fields = {
            25: "samsung SM-S908E",
            26: "BD",
            96: '{"cur_rate":null,"support_etc2":false}',
            102: b"\x16\x07\x12\x17\x02\x0f\x04\x05H]\\B^XF\r\x17:\n\x03\x0eWXv\x0fLW7BQ\x02\t\x11i\\\x02a",
            104: 59333,
            105: 1,
            106: "https://dl-bs.ggpolarbear.com/live/ABHotUpdates/|https://core-bs.ggpolarbear.com/live/ABHotUpdates/|6a424c8e961f5b2ca2bb70259b5a2685",
            107: "1.d730388340c30660",
            108: _GGRE_BLOB,
        }
        full_payload = _merge_pb_fields(base_payload, extra_fields)
        return await aes_encrypt(full_payload, DEFAULT_AES_KEY, DEFAULT_AES_IV)
    except Exception as e:
        print(f"[BUILD ERROR] {e}")
        return None


async def send_majorlogin(client_http, data, release_version, server_url):
    try:
        url = f"{server_url}MajorLogin" if server_url.endswith('/') else f"{server_url}/MajorLogin"
        req_headers = DEFAULT_HEADERS.copy()
        req_headers["ReleaseVersion"] = str(release_version)
        response = await client_http.post(url, headers=req_headers, data=data)
        if response.status_code != 200 or len(response.content) < 40:
            return None
        res_proto = MajoRLoGinrEs_pb2.MajorLoginRes()
        try: res_proto.ParseFromString(response.content)
        except Exception: pass
        if not (res_proto.account_uid and res_proto.token):
            for offset in range(min(128, len(response.content))):
                try:
                    c = MajoRLoGinrEs_pb2.MajorLoginRes()
                    c.ParseFromString(response.content[offset:])
                    if c.account_uid and c.token: res_proto = c; break
                except Exception: pass
        if not (res_proto.account_uid and res_proto.token):
            print(f"[MAJORLOGIN RESPONSE] HTTP 200, bytes={len(response.content)}, but account_uid/token missing")
        parsed = Parser().parse(response.content.hex())
        dict_res = await parse_results(parsed)
        raw_key = get_proto_field(dict_res, 22)
        raw_iv = get_proto_field(dict_res, 23)
        if isinstance(raw_key, str):
            try: raw_key = bytes.fromhex(raw_key)
            except Exception: raw_key = None
        if isinstance(raw_iv, str):
            try: raw_iv = bytes.fromhex(raw_iv)
            except Exception: raw_iv = None
        key_val = res_proto.key if len(res_proto.key) == 16 else (raw_key if isinstance(raw_key, bytes) and len(raw_key) == 16 else AES_KEY)
        iv_val = res_proto.iv if len(res_proto.iv) == 16 else (raw_iv if isinstance(raw_iv, bytes) and len(raw_iv) == 16 else AES_IV)
        res_proto.key = key_val
        res_proto.iv = iv_val
        if not res_proto.url: res_proto.url = server_url
        return res_proto
    except Exception as e:
        print(f"[MAJORLOGIN ERROR] {e}")
        return None


async def send_getlogin(client_http, data, base_url, token, release_version):
    try:
        url = f"{base_url.rstrip('/')}/GetLoginData"
        req_headers = DEFAULT_HEADERS.copy()
        req_headers["ReleaseVersion"] = str(release_version)
        req_headers['Authorization'] = f"Bearer {token}"
        response = await client_http.post(url, headers=req_headers, data=data)
        if response.status_code != 200: return None
        res_proto = PorTs_pb2.GetLoginData()
        try: res_proto.ParseFromString(response.content)
        except Exception: pass
        parsed = Parser().parse(response.content.hex())
        dict_res = await parse_results(parsed)
        return res_proto, dict_res
    except Exception as e:
        print(f"[GETLOGIN ERROR] {e}")
        return None


async def do_login(uid, password, region_pref="IND"):
    async with httpx.AsyncClient(verify=False, timeout=15.0) as client_http:
        print("[*] Fetching version config...")
        vc = await version_config(client_http, region_pref)
        if not vc:
            print("[-] Version config error"); return None
        release_version, client_version, server_url = vc
        print(f"[+] Version: {client_version} | Release: {release_version}")

        print("[*] Getting Access Token...")
        tg = await get_access_token(client_http, uid, password)
        if not tg:
            print("[-] Invalid credentials"); return None
        open_id, access_token, platform = tg

        print("[*] Building MajorLogin payload...")
        payload = await build_majorlogin_payload(open_id, access_token, platform, client_version)
        if not payload:
            print("[-] Build failed"); return None

        major_res = await send_majorlogin(client_http, payload, release_version, server_url)
        if not major_res or not major_res.account_uid:
            print("[-] MajorLogin rejected"); return None

        print("[*] Getting Login Data...")
        gl = await send_getlogin(client_http, payload, major_res.url, major_res.token, release_version)
        if not gl:
            print("[-] GetLoginData failed"); return None
        res_proto, dict_res = gl

        online_addr = res_proto.Online_IP_Port or get_proto_field(dict_res, 14, "0.0.0.0:0")
        if ':' in online_addr:
            online_ip, online_port = online_addr.split(":")
        else:
            online_ip, online_port = "0.0.0.0", "0"

        chat_addr = res_proto.AccountIP_Port or get_proto_field(dict_res, 32, online_addr)
        if ':' in chat_addr:
            chat_ip, chat_port = chat_addr.split(":")
        else:
            chat_ip, chat_port = online_ip, online_port

        clan_id_val = getattr(res_proto, 'Clan_ID', None)
        if not clan_id_val:
            raw_cid = get_proto_field(dict_res, 20, 0)
            try:
                clan_id_val = int(raw_cid)
            except Exception:
                clan_id_val = 0

        clan_data_val = getattr(res_proto, 'Clan_Compiled_Data', None)
        if not clan_data_val:
            clan_data_val = str(get_proto_field(dict_res, 55, "") or "")

        # Sync back to res_proto if possible
        if not getattr(res_proto, 'Clan_ID', None) and clan_id_val:
            try: res_proto.Clan_ID = int(clan_id_val)
            except Exception: pass
        if not getattr(res_proto, 'Clan_Compiled_Data', None) and clan_data_val:
            try: res_proto.Clan_Compiled_Data = str(clan_data_val)
            except Exception: pass

        return {
            "bot_uid":      str(major_res.account_uid),
            "token":        major_res.token,
            "region":       major_res.region or region_pref,
            "key":          major_res.key or AES_KEY,
            "iv":           major_res.iv or AES_IV,
            "timestamp":    major_res.timestamp or int(time.time()),
            "online_ip":    online_ip,
            "online_port":  online_port,
            "chat_ip":      chat_ip,
            "chat_port":    chat_port,
            "account_name": res_proto.AccountName or get_proto_field(dict_res, 4, "Unknown"),
            "clan_id":      clan_id_val or 0,
            "clan_data":    clan_data_val or "",
            "login_data":   res_proto,
            "server_url":   major_res.url,
        }
