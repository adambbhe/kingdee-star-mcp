"""签名算法单测：逐条对齐金蝶官方 PHP SDK 的行为。运行：pytest -q"""
import base64
import hashlib
import hmac

from kingdee_star import signer


def _php_hash_hmac_hex(msg, key):
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def test_app_signature_is_base64_of_hex_not_raw():
    """金蝶特有的坑：base64 的输入是 hex 字符串，不是 raw digest。"""
    sig = signer.app_signature("testAppKey", "secret123")
    decoded = base64.b64decode(sig).decode()
    assert len(decoded) == 64                      # 是 64 位 hex
    assert decoded == _php_hash_hmac_hex("testAppKey", "secret123")
    assert len(sig) == 88                          # base64(64字节) = 88 字符
    # 不能等于 base64(raw digest)
    raw = base64.b64encode(hmac.new(b"secret123", b"testAppKey", hashlib.sha256).digest()).decode()
    assert sig != raw


def test_php_urlencode_matches_php_semantics():
    assert signer.php_urlencode("/jdy/v2/fi/account_type") == "%2Fjdy%2Fv2%2Ffi%2Faccount_type"
    assert signer.php_urlencode("a b") == "a+b"          # 空格 -> '+'
    assert signer.php_urlencode("a~b") == "a%7Eb"        # PHP urlencode 会转义 '~'
    assert signer.php_urlencode("a-b_c.d") == "a-b_c.d"  # 这三个不转义


def test_php_rawurlencode_keeps_tilde():
    assert signer.php_rawurlencode("a~b") == "a~b"       # rawurlencode 保留 '~'
    assert signer.php_rawurlencode("a b") == "a%20b"     # 空格 -> %20，不是 '+'
    assert signer.php_rawurlencode("/x") == "%2Fx"


def test_canonical_query_double_encodes():
    """PHP: rawurlencode(rawurlencode($k)) . '=' . rawurlencode(rawurlencode($v))"""
    q = signer.canonical_query({"app_key": "kr/Ve", "app_signature": "a+b=="})
    # '/' -> %2F -> %252F ；'=' -> %3D -> %253D
    assert q == "app_key=kr%252FVe&app_signature=a%252Bb%253D%253D"


def test_canonical_query_preserves_insertion_order_not_sorted():
    """PHP 按 foreach 插入顺序拼，不排序 —— 排序会导致验签失败。"""
    assert signer.canonical_query({"b": "1", "a": "2"}) == "b=1&a=2"


def test_string_to_sign_layout():
    s = signer.string_to_sign("get", "/jdy/v2/fi/account_type", {"app_key": "K"},
                              nonce="1234567", timestamp="1700000000000")
    assert s == (
        "GET\n"
        "%2Fjdy%2Fv2%2Ffi%2Faccount_type\n"
        "app_key=K\n"
        "x-api-nonce:1234567\n"
        "x-api-timestamp:1700000000000\n"
    )
    assert s.endswith("\n")            # 末尾换行不能少
    assert s.count("\n") == 5          # 5 段


def test_string_to_sign_header_names_lowercase_and_nonce_first():
    s = signer.string_to_sign("GET", "/p", {}, nonce="7", timestamp="9")
    assert "x-api-nonce:7" in s and "X-Api-Nonce" not in s
    assert s.index("x-api-nonce") < s.index("x-api-timestamp")


def test_empty_query_leaves_blank_segment():
    s = signer.string_to_sign("GET", "/p", {}, nonce="7", timestamp="9")
    assert s == "GET\n%2Fp\n\nx-api-nonce:7\nx-api-timestamp:9\n"


def test_build_headers_full_set():
    h = signer.build_headers("GET", "/jdy/v2/sys/current_user_info", {},
                             client_id="100001", client_secret="isvsecret",
                             app_token="TK", nonce="1234567", timestamp="1700000000000")
    assert h["X-Api-ClientID"] == "100001"
    assert h["X-Api-Auth-Version"] == "2.0"
    assert h["X-Api-SignHeaders"] == "X-Api-TimeStamp,X-Api-Nonce"
    assert h["X-Api-TimeStamp"] == "1700000000000"
    assert h["X-Api-Nonce"] == "1234567"
    assert h["app-token"] == "TK"
    # 签名密钥必须是 ISV client_secret
    expect = base64.b64encode(_php_hash_hmac_hex(
        signer.string_to_sign("GET", "/jdy/v2/sys/current_user_info", {},
                              "1234567", "1700000000000"), "isvsecret").encode()).decode()
    assert h["X-Api-Signature"] == expect


def test_build_headers_is_deterministic_given_nonce_and_ts():
    kw = dict(client_id="c", client_secret="s", nonce="1111111", timestamp="1700000000000")
    a = signer.build_headers("GET", "/p", {"x": "1"}, **kw)
    b = signer.build_headers("GET", "/p", {"x": "1"}, **kw)
    assert a["X-Api-Signature"] == b["X-Api-Signature"]


def test_signature_changes_with_path_and_query():
    kw = dict(client_id="c", client_secret="s", nonce="1", timestamp="2")
    base = signer.build_headers("GET", "/p", {}, **kw)["X-Api-Signature"]
    assert signer.build_headers("GET", "/q", {}, **kw)["X-Api-Signature"] != base
    assert signer.build_headers("GET", "/p", {"a": "1"}, **kw)["X-Api-Signature"] != base
    assert signer.build_headers("POST", "/p", {}, **kw)["X-Api-Signature"] != base
