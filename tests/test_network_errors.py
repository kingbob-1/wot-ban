# -*- coding: utf-8 -*-
"""T3 网络诊断加固测试：异常分类 / 中文提示 / 代理凭据打码 / 语义不变。

全部离线：伪造异常 + 注入 fake opener / 假 session，不发任何真实网络请求。

覆盖
----
1) ``net_errors`` 分类：DNS / 代理（含 socks）/ 超时 / TLS / 连接重置 / 连接拒绝 /
   HTTP 风控码 / 普通 HTTP / 其它；统一结构（kind / 中文提示 / 建议 / 日志字段）；
2) 代理凭据打码：URL userinfo、代理环境变量、诊断日志整行均不含账号密码；
3) ``fetcher/client.py``：``FetchError`` 带分类结论 + 建议；诊断落日志；≥2s 限流下限、
   重试次数、风控码立即中止语义不变；
4) ``stats/box_client.py``：失败不抛异常、``last_error`` 分类化；**只有代理类错误**
   允许一次直连回退（403 不回退、不绕过）；熔断/重试语义不变；
5) ``messages.py``：更新失败文案含分类 + 下一步（网络/代理/VPN、重试、log 日志位置），
   风控中止文案保持合规口径。
"""
import logging
import socket
import ssl
import sys
import urllib.error
from datetime import datetime, timedelta
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

requests = pytest.importorskip("requests")

from src.config import Config  # noqa: E402
from src.fetcher import client as client_module  # noqa: E402
from src.fetcher import messages  # noqa: E402
from src.fetcher import net_errors  # noqa: E402
from src.stats import box_client  # noqa: E402
from src.store import db  # noqa: E402


# ---------------------------------------------------------------- 假件
class FakeClock:
    """注入限流用假时钟：sleep 推进虚拟时间并记录（client 的 ≥2s 限流会用到）。"""

    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(round(float(seconds), 3))
        self.now += float(seconds)

    def clock(self):
        return self.now


class FakeOpener:
    """按顺序抛出预设异常 / 返回预设响应的 opener 替身（替代 urllib opener，不联网）。"""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def open(self, request, timeout=None):
        self.calls += 1
        item = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(item, BaseException):
            raise item
        return item


class FakeUrllibResponse:
    """urllib 响应的最小替身（with 语句 + status + read）。"""

    def __init__(self, body=b"{}", status=200):
        self.body = body
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def read(self):
        return self.body


class FakeHttpResponse:
    """requests 响应的最小替身（status_code / text）。"""

    def __init__(self, text="", status_code=200):
        self.text = text
        self.status_code = status_code
        self.content = str(text).encode("utf-8")


class FakeSession:
    """按顺序返回预设响应 / 抛出预设异常，记录 URL、trust_env 取值。"""

    def __init__(self, outcomes, trust_env=True):
        self.outcomes = list(outcomes)
        self.urls = []
        self.headers = {}
        self.trust_env = trust_env
        self.trust_env_history = []

    def get(self, url, timeout=None):
        self.urls.append(url)
        self.trust_env_history.append(self.trust_env)
        item = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(item, BaseException):
            raise item
        return item


class CollectorHandler(logging.Handler):
    """收集日志行（用于断言诊断字段与凭据打码）。"""

    def __init__(self, records):
        super().__init__()
        self.records = records

    def emit(self, record):
        try:
            self.records.append(record.getMessage())
        except Exception:  # noqa: BLE001 - 测试收集器不得影响主流程
            pass


def _fake_config(tmp_path):
    """临时目录配置（不触碰真实 data/log）。"""
    return Config(project_root=tmp_path, archive_dir=tmp_path / "archive",
                  db_path=tmp_path / "net-errors.db", data_dir=tmp_path, log_dir=tmp_path)


def _make_client(tmp_path, outcomes, **kwargs):
    """构造注入假时钟 / 假 opener 的 RateLimitedClient。"""
    clock = FakeClock()
    cfg = _fake_config(tmp_path)
    kwargs.setdefault("sleep", clock.sleep)
    kwargs.setdefault("clock", clock.clock)
    kwargs.setdefault("opener", FakeOpener(outcomes))
    return client_module.RateLimitedClient(cfg=cfg, **kwargs), clock


def _make_box_client(tmp_path, outcomes, **kwargs):
    """构造注入假 session / 假时钟的内存库 BoxClient。"""
    clock = FakeClock()
    session = kwargs.pop("session", None)
    if session is None:
        session = FakeSession(outcomes)
    conn = db.connect(":memory:")
    client = box_client.BoxClient(config=_fake_config(tmp_path), conn=conn, session=session,
                                  sleep=clock.sleep, **kwargs)
    return client, conn, session, clock


def _attach_collector(logger, records):
    """挂一个收集 handler（调用方负责用 ``_detach_collector`` 摘掉）。"""
    handler = CollectorHandler(records)
    logger.addHandler(handler)
    return handler


def _detach_collector(logger, handler):
    """摘掉收集 handler。"""
    logger.removeHandler(handler)


def _recent_battle_time(days_ago=1):
    return (datetime.now().astimezone() - timedelta(days=days_ago)).isoformat(timespec="seconds")


def _diagnosed_fetch_error(exception, url="https://profile.wg.360.cn/wstop/index"):
    """按 client.py 的方式构造带 diagnosis 的 FetchError。"""
    diagnosis = net_errors.classify_exception(exception, url=url)
    return client_module.FetchError(diagnosis.user_text(), diagnosis=diagnosis)


def _raise_gaierror():
    return socket.gaierror(-2, "Name or service not known")


def _dns_error():
    """requests 风格 DNS 失败：ConnectionError 包裹 gaierror（请求真实链路同构）。"""
    error = requests.exceptions.ConnectionError(
        "HTTPSConnectionPool(host='profile.wg.360.cn', port=443): Max retries exceeded "
        "with url: /wstop/index (Caused by NameResolutionError(\"Failed to resolve "
        "'profile.wg.360.cn' ([Errno 11001] getaddrinfo failed)\"))")
    error.__cause__ = _raise_gaierror()
    return error


def _dns_error_message_only():
    """只有 message 关键字、没有异常链（urllib3 版本差异兜底）。"""
    return requests.exceptions.ConnectionError(
        "Max retries exceeded (Caused by NameResolutionError('Failed to resolve host'))")


def _proxy_error(message="Unable to connect to proxy"):
    return requests.exceptions.ProxyError(message)


def _proxy_error_with_credentials():
    return requests.exceptions.ProxyError(
        "Unable to connect to proxy http://alice:s3cret@127.0.0.1:7897")


@pytest.fixture(autouse=True)
def _reset_box_circuit():
    """每个用例前后重置进程级熔断状态，避免箱端用例互相串扰。"""
    box_client.reset_circuit_breaker()
    yield
    box_client.reset_circuit_breaker()


# ---------------------------------------------------------------- 分类表
@pytest.mark.parametrize(("factory", "expected_kind"), [
    (_raise_gaierror, net_errors.KIND_DNS),
    (lambda: urllib.error.URLError(_raise_gaierror()), net_errors.KIND_DNS),
    (_dns_error, net_errors.KIND_DNS),
    (_dns_error_message_only, net_errors.KIND_DNS),
    (_proxy_error, net_errors.KIND_PROXY),
    (lambda: _proxy_error("SOCKS5 proxy connection refused"), net_errors.KIND_PROXY),
    (lambda: requests.exceptions.ConnectTimeout("connect timeout"), net_errors.KIND_TIMEOUT),
    (lambda: TimeoutError("timed out"), net_errors.KIND_TIMEOUT),
    (lambda: requests.exceptions.SSLError("certificate verify failed"), net_errors.KIND_TLS),
    (lambda: ssl.SSLError("certificate verify failed"), net_errors.KIND_TLS),
    (lambda: ConnectionResetError(10054, "connection reset by peer"),
     net_errors.KIND_CONN_RESET),
    (lambda: ConnectionRefusedError(10061, "connection refused"),
     net_errors.KIND_CONN_REFUSED),
    (lambda: requests.exceptions.ConnectionError("Failed to establish a new connection"),
     net_errors.KIND_CONNECTION),
    (lambda: RuntimeError("boom"), net_errors.KIND_UNKNOWN),
])
def test_classify_exception_kinds(factory, expected_kind):
    """各分类：异常 → kind / 中文标签 / 建议 / 日志字段齐全（不联网）。"""
    diagnosis = net_errors.classify_exception(factory(), url="https://profile.wg.360.cn/x")
    assert diagnosis.kind == expected_kind, diagnosis.to_dict()
    assert diagnosis.label and diagnosis.label != net_errors.KIND_LABELS[net_errors.KIND_UNKNOWN] \
        or expected_kind == net_errors.KIND_UNKNOWN
    assert diagnosis.conclusion
    assert diagnosis.suggestions, "每个分类都必须给出可执行建议"
    fields = diagnosis.to_log_fields()
    for key in ("net_kind", "net_label", "host", "exc_class", "errno", "proxy_env_present"):
        assert key in fields
    assert fields["host"] == "profile.wg.360.cn"


@pytest.mark.parametrize(("status", "expected_kind"), [
    (403, net_errors.KIND_HTTP_RISK),
    (412, net_errors.KIND_HTTP_RISK),
    (429, net_errors.KIND_HTTP_RISK),
    (503, net_errors.KIND_HTTP_RISK),
    (500, net_errors.KIND_HTTP),
    (404, net_errors.KIND_HTTP),
])
def test_classify_http_status_codes(status, expected_kind):
    """HTTP 状态码：风控码单独成类；普通 5xx/4xx 归 HTTP 异常。"""
    error = urllib.error.HTTPError("https://profile.wg.360.cn/x", status, "msg", None, None)
    diagnosis = net_errors.classify_exception(error, url="https://profile.wg.360.cn/x")
    assert diagnosis.kind == expected_kind
    assert diagnosis.status_code == status
    if expected_kind == net_errors.KIND_HTTP_RISK:
        assert "风控" in diagnosis.conclusion
        assert diagnosis.retryable is False
        assert "不重试" in "".join(diagnosis.suggestions)


def test_risk_status_codes_follow_caller_config():
    """风控码集合由调用方传入（client 传 Config.abort_status_codes）；不传时用默认值。"""
    error = urllib.error.HTTPError("https://x", 404, "msg", None, None)
    assert net_errors.classify_exception(error).kind == net_errors.KIND_HTTP
    assert net_errors.classify_exception(
        error, risk_status_codes=(403, 404)).kind == net_errors.KIND_HTTP_RISK


def test_diagnosis_structure_fields():
    """统一结构：host / 异常类 / errno / 代理环境是否存在（值打码）。"""
    diagnosis = net_errors.classify_exception(
        socket.gaierror(11001, "getaddrinfo failed"),
        url="https://profile.wg.360.cn/wstop/index?day=2026-11-01",
        environ={"HTTPS_PROXY": "socks5h://alice:pass123@127.0.0.1:10808", "PATH": "x"})
    assert diagnosis.kind == net_errors.KIND_DNS
    assert diagnosis.host == "profile.wg.360.cn"
    assert diagnosis.errno == 11001
    assert diagnosis.exception_class == "gaierror"
    assert diagnosis.exception_chain == ("gaierror",)
    assert diagnosis.is_proxy_related is False
    assert diagnosis.retryable is True
    fields = diagnosis.to_log_fields()
    assert fields["net_kind"] == net_errors.KIND_DNS
    assert fields["proxy_env_present"] is True
    assert fields["proxy_env_names"] == "HTTPS_PROXY"
    assert "pass123" not in fields["proxy_env_values"]
    assert "***@" in fields["proxy_env_values"]
    assert "pass123" not in diagnosis.log_summary()


def test_exception_chain_is_expanded():
    """异常链展开：外层无关键字时，靠链上的 gaierror 也能识别 DNS。"""
    inner = socket.gaierror(-2, "Name or service not known")
    outer = RuntimeError("wrapped")
    outer.__cause__ = inner
    chain = net_errors.exception_chain(outer)
    assert [type(item).__name__ for item in chain][:2] == ["RuntimeError", "gaierror"]
    assert net_errors.classify_exception(outer).kind == net_errors.KIND_DNS


# ---------------------------------------------------------------- 打码 / host
def test_mask_credentials_url_userinfo():
    """代理 URL 的账号密码必须整体打码；无凭据 URL 原样保留。"""
    masked = net_errors.mask_credentials("socks5h://alice:s3cret@127.0.0.1:10808")
    assert masked == "socks5h://***@127.0.0.1:10808"
    assert "alice" not in masked and "s3cret" not in masked
    assert net_errors.mask_credentials("http://127.0.0.1:7897") == "http://127.0.0.1:7897"
    assert net_errors.mask_credentials("") == ""
    assert net_errors.mask_credentials(None) == ""
    assert net_errors.mask_credentials("Authorization: Basic dXNlcjpwYXNz") == "Authorization: ***"
    # 文本里多个 URL 一并打码
    text = net_errors.mask_credentials(
        "代理 A=socks5h://u1:p1@127.0.0.1:10808 代理 B=http://u2:p2@10.0.0.2:8080")
    assert "u1" not in text and "p1" not in text and "u2" not in text and "p2" not in text
    assert text.count("***@") == 2


def test_proxy_env_snapshot_masks_values():
    """代理环境变量快照：present / names / values（值已打码）。"""
    snapshot = net_errors.proxy_env_snapshot({
        "HTTPS_PROXY": "socks5h://bob:hunter2@127.0.0.1:1080",
        "http_proxy": "http://127.0.0.1:7897",
        "PATH": "C:/Windows",
    })
    assert snapshot["present"] is True
    assert snapshot["names"] == ["HTTPS_PROXY", "http_proxy"]
    assert "hunter2" not in snapshot["values"]["HTTPS_PROXY"]
    assert snapshot["values"]["HTTPS_PROXY"].endswith("***@127.0.0.1:1080")
    assert net_errors.proxy_env_snapshot({})["present"] is False


def test_log_diagnosis_masks_credentials():
    """诊断日志整行（含异常摘要与代理环境值）不得泄露账号密码。"""
    records = []
    logger = logging.getLogger("test.net_errors.logmask")
    logger.setLevel(logging.WARNING)
    handler = _attach_collector(logger, records)
    try:
        error = _proxy_error_with_credentials()
        diagnosis = net_errors.classify_exception(
            error, url="http://wotbox.ouj.com/wotbox/index.php",
            environ={"HTTPS_PROXY": "http://alice:s3cret@127.0.0.1:7897"})
        net_errors.log_diagnosis(logger, diagnosis, context="测试上下文")
    finally:
        _detach_collector(logger, handler)
    assert records, "诊断日志必须写出"
    text = "\n".join(records)
    assert "net_kind=proxy" in text
    assert "host=wotbox.ouj.com" in text
    assert "proxy_env_present=True" in text
    assert "***" in text
    assert "s3cret" not in text and "alice:s3cret" not in text


def test_log_diagnosis_renders_false_boolean_fields():
    """代理环境未设置时日志字段必须写 False（不能为空串，否则无法区分「没设置」与「没采集」）。"""
    records = []
    logger = logging.getLogger("test.net_errors.boolfield")
    logger.setLevel(logging.WARNING)
    handler = _attach_collector(logger, records)
    try:
        diagnosis = net_errors.classify_exception(_raise_gaierror(), url="https://x.invalid/y",
                                                  environ={})
        net_errors.log_diagnosis(logger, diagnosis, context="测试")
    finally:
        _detach_collector(logger, handler)
    text = "\n".join(records)
    assert "proxy_env_present=False" in text


def test_host_from_url_and_domain_suffix():
    """host 解析去凭据；域名后缀匹配不允许 ``evil.com`` 冒充。"""
    assert net_errors.host_from_url("https://profile.wg.360.cn/wstop/index?day=1") == \
        "profile.wg.360.cn"
    assert net_errors.host_from_url("http://user:pw@wotbox.ouj.com/x") == "wotbox.ouj.com"
    assert net_errors.host_from_url("") == ""
    assert net_errors.host_from_url("not a url") == ""
    assert net_errors.is_host_in_domains("http://wotbox.ouj.com/x", ("ouj.com",)) is True
    assert net_errors.is_host_in_domains("https://wotapp.ouj.com/?r=x", ("ouj.com",)) is True
    assert net_errors.is_host_in_domains("http://wotbox.ouj.com.evil.example/x",
                                        ("ouj.com",)) is False


# ---------------------------------------------------------------- fetcher/client
def test_client_limit_floor_and_retry_policy_unchanged(tmp_path):
    """合规语义不变：间隔下限 2s、重试次数取配置（默认 3）、风控码表不变。"""
    client, _clock = _make_client(tmp_path, [FakeUrllibResponse()], interval=0.5)
    assert client.interval == 2.0
    assert client.retries == _fake_config(tmp_path).retry_times == 3
    assert client.abort_codes == {403, 412, 429, 503}


def test_client_dns_failure_classified_and_retried(tmp_path):
    """DNS 失败：按配置重试 3 次后抛 FetchError，文案含分类结论与建议。"""
    client, clock = _make_client(tmp_path, [urllib.error.URLError(_raise_gaierror())])
    with pytest.raises(client_module.FetchError) as excinfo:
        client.get_bytes("https://profile.wg.360.cn/wstop/index")
    error = excinfo.value
    assert client.request_count == 3
    assert client.opener.calls == 3
    assert clock.sleeps == [5.0, 10.0]           # 仅退避；限流未触发额外 sleep
    assert error.diagnosis is not None
    assert error.diagnosis.kind == net_errors.KIND_DNS
    text = str(error)
    assert "DNS 解析失败" in text
    assert "建议" in text and "代理" in text       # 可执行的下一步（关闭代理/VPN）
    assert client.last_diagnosis is error.diagnosis


@pytest.mark.parametrize("status", [403, 412, 429, 503])
def test_client_risk_control_aborts_immediately(tmp_path, status):
    """风控码：立即中止、不重试、无退避 sleep（合规要求不变）。"""
    client, clock = _make_client(tmp_path, [FakeUrllibResponse(status=status)])
    with pytest.raises(client_module.RiskControlAbort) as excinfo:
        client.get_bytes("https://profile.wg.360.cn/wstop/index")
    assert excinfo.value.status_code == status
    assert client.request_count == 1
    assert client.opener.calls == 1
    assert clock.sleeps == []


def test_client_risk_control_via_http_error_aborts(tmp_path):
    """HTTPError 形式的风控码同样立即中止（不进入分类重试）。"""
    error = urllib.error.HTTPError("https://profile.wg.360.cn/x", 403, "Forbidden", None, None)
    client, _clock = _make_client(tmp_path, [error])
    with pytest.raises(client_module.RiskControlAbort):
        client.get_bytes("https://profile.wg.360.cn/wstop/index")
    assert client.request_count == 1


def test_client_http_500_classified(tmp_path):
    """普通 HTTP 500：分类为 HTTP 异常（非风控），重试后抛分类文案。"""
    error = urllib.error.HTTPError("https://x", 500, "Server Error", None, None)
    client, _clock = _make_client(tmp_path, [error])
    with pytest.raises(client_module.FetchError) as excinfo:
        client.get_bytes("https://profile.wg.360.cn/wstop/index")
    assert client.request_count == 3
    assert excinfo.value.diagnosis.kind == net_errors.KIND_HTTP
    assert "500" in str(excinfo.value)


def test_client_recovers_on_retry(tmp_path):
    """第 1 次 DNS 失败、第 2 次成功：只请求 2 次，返回数据且不抛。"""
    client, _clock = _make_client(tmp_path, [
        urllib.error.URLError(_raise_gaierror()), FakeUrllibResponse(b'{"ok": 1}')])
    assert client.get_bytes("https://profile.wg.360.cn/wstop/index") == b'{"ok": 1}'
    assert client.request_count == 2


def test_client_diagnostics_logged_with_masked_credentials(tmp_path, monkeypatch):
    """诊断日志字段齐全且不泄露代理凭据（客户端走无代理 opener，仅记录环境）。"""
    monkeypatch.setenv("HTTPS_PROXY", "socks5h://alice:s3cret@127.0.0.1:10808")
    records = []
    logger = client_module.LOGGER
    handler = _attach_collector(logger, records)
    client, _clock = _make_client(
        tmp_path,
        [urllib.error.URLError(
            "proxy error: unable to connect to proxy socks5h://alice:s3cret@127.0.0.1:10808")])
    try:
        with pytest.raises(client_module.FetchError):
            client.get_bytes("https://profile.wg.360.cn/wstop/index")
    finally:
        _detach_collector(logger, handler)
    text = "\n".join(records)
    assert "net_kind=proxy" in text
    assert "host=profile.wg.360.cn" in text
    assert "proxy_env_present=True" in text
    assert "***" in text
    assert "s3cret" not in text and "alice:s3cret" not in text


# ---------------------------------------------------------------- stats/box_client
INDEX_HTML = (
    '<input id="p_id" value="1000000004">'
    '<p class="name">测试玩家</p>'
    '<em>战斗力</em><span class="num">1376</span>'
    'win-rate-1k" win-rate="55"'
    '<p class="total">总 12345</p>'
    '更新时间：2026-11-20 12:00'
)


def test_box_proxy_failure_falls_back_to_direct_once(tmp_path):
    """代理类失败 → 一次直连回退成功：不抛异常、后续请求保持直连、仍受 ≥2s 限流。"""
    client, conn, session, clock = _make_box_client(
        tmp_path, [_proxy_error(), FakeHttpResponse(INDEX_HTML)])
    try:
        assert "ouj.com" in client._box_domains()
        stats = client.get_player_stats(account_id=1000000004)
        assert stats is not None and stats.account_id == 1000000004
        assert client.request_count == 2
        assert client.direct_fallback_attempts == 1
        assert client.direct_mode is True
        assert session.trust_env is False
        assert session.trust_env_history == [True, False]
        assert any(wait >= 2.0 for wait in clock.sleeps)   # 回退前仍等满限流间隔
        assert box_client.circuit_breaker_state()["consecutive_failures"] == 0
        assert client.last_error is None
        # 后续请求走直连，不再尝试代理（回退机会只有一次）
        assert client.get_player_stats(account_id=1000000004, force_refresh=True) is not None
        assert client.request_count == 3
        assert client.direct_fallback_attempts == 1
        assert session.trust_env_history[-1] is False
    finally:
        conn.close()


def test_box_proxy_fallback_failure_degrades_without_raising(tmp_path):
    """代理失败且直连也失败：返回 None（不抛），熔断计数与冷却语义不变。"""
    client, conn, session, _clock = _make_box_client(tmp_path, [_proxy_error(), _proxy_error()])
    try:
        assert client.get_player_stats(account_id=1000000004) is None
        assert client.request_count == 3           # 1 代理 + 1 直连回退 + 1 重试
        assert client.direct_mode is False
        assert session.trust_env is True           # 回退失败后恢复原会话设置
        assert client.is_in_cooldown() is True     # 连续 2 次失败 → 熔断
        assert "代理" in (client.last_error or "")
        assert client.last_diagnosis.kind == net_errors.KIND_PROXY
        state = box_client.circuit_breaker_state()
        assert state["last_reason"].startswith("network")
    finally:
        conn.close()


def test_box_dns_failure_classified_no_fallback(tmp_path):
    """DNS 类失败不触发直连回退（回退仅限代理类）；last_error 中文分类化。"""
    client, conn, session, _clock = _make_box_client(tmp_path, [_dns_error()])
    try:
        assert client.get_player_stats(account_id=1000000004) is None
        assert client.request_count == 2            # 重试 1 次（共 2 次尝试）
        assert client.direct_fallback_attempts == 0
        assert client.direct_mode is False
        assert session.trust_env is True
        assert client.last_diagnosis.kind == net_errors.KIND_DNS
        assert "DNS 解析失败" in (client.last_error or "")
        assert client.is_in_cooldown() is True
    finally:
        conn.close()


def test_box_connection_refused_classified(tmp_path):
    """连接拒绝（非代理）：分类化文案、不回退、不抛异常。"""
    client, conn, _session, _clock = _make_box_client(
        tmp_path, [ConnectionRefusedError(10061, "connection refused")])
    try:
        assert client.get_player_stats(account_id=1000000004) is None
        assert client.direct_fallback_attempts == 0
        assert client.last_diagnosis.kind == net_errors.KIND_CONN_REFUSED
        assert "连接被拒绝" in (client.last_error or "")
    finally:
        conn.close()


def test_box_403_never_falls_back(tmp_path):
    """HTTP 403：不直连回退（不得绕过风控）；重试 1 次后熔断，语义与改前一致。"""
    client, conn, session, _clock = _make_box_client(tmp_path, [FakeHttpResponse("", 403)])
    try:
        stats = client.get_battle_stats(2315991864109994844, "测试玩家",
                                        battle_time=_recent_battle_time(1))
        assert stats is None
        assert client.request_count == 2            # 单次重试，共 2 次尝试
        assert client.direct_fallback_attempts == 0
        assert session.trust_env is True
        assert client.is_in_cooldown() is True
        assert "HTTP 403" in box_client.circuit_breaker_state()["last_reason"]
        assert "HTTP 403" in (client.last_error or "")
    finally:
        conn.close()


def test_box_direct_fallback_gating(tmp_path):
    """回退门槛：仅代理类 + 国内盒子域名 + 每实例一次；开关可关闭。"""
    client, conn, _session, _clock = _make_box_client(tmp_path, [FakeHttpResponse(INDEX_HTML)])
    try:
        proxy_diagnosis = net_errors.classify_exception(
            _proxy_error(), url="http://wotbox.ouj.com/x")
        dns_diagnosis = net_errors.classify_exception(
            _raise_gaierror(), url="http://wotbox.ouj.com/x")
        other_host = net_errors.classify_exception(
            _proxy_error(), url="http://example.com/x")
        assert client._should_direct_fallback(proxy_diagnosis, "http://wotbox.ouj.com/x") is True
        assert client._should_direct_fallback(dns_diagnosis, "http://wotbox.ouj.com/x") is False
        assert client._should_direct_fallback(other_host, "http://example.com/x") is False
        client.direct_fallback_attempts = 1
        assert client._should_direct_fallback(proxy_diagnosis, "http://wotbox.ouj.com/x") is False
    finally:
        conn.close()
    disabled, disabled_conn, disabled_session, _disabled_clock = _make_box_client(
        tmp_path, [_proxy_error(), _proxy_error()], direct_fallback=False)
    try:
        assert disabled.get_player_stats(account_id=1000000004) is None
        assert disabled.direct_fallback_attempts == 0
        assert disabled_session.trust_env is True
        assert disabled.request_count == 2
    finally:
        disabled_conn.close()


def test_box_last_error_classified_for_http_500(tmp_path):
    """普通非 200（非风控）也分类化提示；不进入熔断（风控码表未命中）。"""
    client, conn, _session, _clock = _make_box_client(tmp_path, [FakeHttpResponse("", 500)])
    try:
        assert client.get_battle_stats(2315991864109994844, "测试玩家",
                                       battle_time=_recent_battle_time(1)) is None
        assert "HTTP 500" in (client.last_error or "")
        assert client.is_in_cooldown() is False
        assert client.direct_fallback_attempts == 0
    finally:
        conn.close()


# ---------------------------------------------------------------- messages
def test_msg_update_failed_carries_classification_and_next_steps():
    """更新失败文案：分类结论 + 网络/代理/VPN + 重试 + log 日志位置（单行）。"""
    error = _diagnosed_fetch_error(socket.gaierror(-2, "Name or service not known"))
    text = messages.msg_update_failed(error)
    assert "更新名单失败" in text
    assert "DNS 解析失败" in text
    assert "代理" in text and "VPN" in text
    assert "重试" in text
    assert "log" in text and "wot-ban.log" in text
    assert "\n" not in text and "\r" not in text


def test_msg_update_failed_plain_error_fallback():
    """无分类信息（如解析失败）也要给下一步与日志位置，不泄露细节结构。"""
    text = messages.msg_update_failed(ValueError("官方接口返回无法解析（缺少最新批次日）"))
    assert "更新名单失败" in text
    assert "官方接口返回无法解析" in text
    assert "代理" in text and "重试" in text
    assert "wot-ban.log" in text
    assert "\n" not in text


def test_msg_update_failed_masks_proxy_credentials():
    """代理凭据不得出现在面向用户的失败文案里。"""
    error = _diagnosed_fetch_error(_proxy_error_with_credentials(),
                                   url="https://profile.wg.360.cn/wstop/index")
    text = messages.msg_update_failed(error)
    assert "代理" in text
    assert "s3cret" not in text and "alice:s3cret" not in text


def test_msg_update_aborted_keeps_compliance_wording():
    """风控中止文案：仍保留「不重试、不绕过」合规口径，并补日志指引。"""
    text = messages.msg_update_aborted(429)
    assert "风控" in text and "429" in text
    assert "不重试" in text and "不绕过" in text
    assert "wot-ban.log" in text
    assert "\n" not in text
