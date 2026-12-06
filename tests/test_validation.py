import socket
from collections.abc import Iterator
from unittest.mock import Mock

import pytest

from playwright_blocker import validate_url


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    lookup = Mock(side_effect=AssertionError("Unexpected DNS lookup"))
    connect = Mock(side_effect=AssertionError("Unexpected target connection"))
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, lookup)
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, connect)
    monkeypatch.setattr(socket, "create_connection", connect)
    yield
    lookup.assert_not_called()
    connect.assert_not_called()


@pytest.mark.parametrize(
    "host",
    [
        "8.8.8.8",
        "1.1.1.1",
        "192.0.0.9",
        "192.0.0.10",
        "192.88.99.1",
        "[2606:4700:4700::1111]",
        "[2001:4860:4860::8888]",
        "[::ffff:8.8.8.8]",
        "[::ffff:192.88.99.1]",
        "[2001:1::1]",
        "[2001:1::2]",
        "[2001:3::1]",
        "[2001:4:112::1]",
        "[2001:20::1]",
        "[2001:30::1]",
        "[3ffe:ffff:ffff:ffff:ffff:ffff:ffff:ffff]",
        "[3fff:1000::]",
    ],
)
def test_public_ip_literals_need_no_dns(host: str) -> None:
    validate_url(f"https://{host}/")


@pytest.mark.parametrize(
    "host",
    [
        "0.0.0.0",
        "0.1.2.3",
        "10.0.0.1",
        "100.64.0.1",
        "100.127.255.254",
        "127.0.0.1",
        "127.255.255.254",
        "169.254.169.254",
        "172.16.0.1",
        "172.31.255.254",
        "192.0.0.8",
        "192.0.0.11",
        "192.0.0.170",
        "192.0.2.1",
        "192.168.1.1",
        "198.18.0.1",
        "198.51.100.1",
        "203.0.113.1",
        "224.0.0.1",
        "239.255.255.254",
        "240.0.0.1",
        "255.255.255.255",
        "[::]",
        "[::1]",
        "[::127.0.0.1]",
        "[::ffff:127.0.0.1]",
        "[::ffff:10.0.0.1]",
        "[::ffff:100.64.0.1]",
        "[::ffff:224.0.0.1]",
        "[64:ff9b::7f00:1]",
        "[64:ff9b::808:808]",
        "[64:ff9b:1::1]",
        "[100::1]",
        "[2001::1]",
        "[2001:1::3]",
        "[2001:2::1]",
        "[2001:db8::1]",
        "[2002:0808:0808::1]",
        "[3fff::]",
        "[3fff::1]",
        "[3fff:fff:ffff:ffff:ffff:ffff:ffff:ffff]",
        "[fc00::1]",
        "[fd00:ec2::254]",
        "[fe80::1]",
        "[fec0::]",
        "[fec0::1]",
        "[feff:ffff:ffff:ffff:ffff:ffff:ffff:ffff]",
        "[ff02::1]",
    ],
)
def test_unsafe_ip_literals_need_no_dns(host: str) -> None:
    with pytest.raises(ValueError):
        validate_url(f"http://{host}/")


@pytest.mark.parametrize(
    ("url", "blocked"),
    [
        ("http://2130706433/", True),
        ("http://0x7f000001/", True),
        ("http://0177.0.0.1/", True),
        ("http://127.1/", True),
        ("http://127.000.000.001/", True),
        ("http://127.0.0.1./", True),
        ("http://%31%32%37.0.0.1/", True),
        ("http://１２７.０.０.１/", True),
        ("http://127。0。0。1/", True),
        ("http://127.0.0.1\\@safe.test/", True),
        ("http://[::ffff:7f00:1]/", True),
        ("http://[fe80::1%25en0]/", True),
        ("http://[::ffff:127.0.0.1%25en0]/", True),
        ("http://134744072/", False),
        ("http://0x08080808/", False),
        ("http://010.010.010.010/", False),
        ("http://8.8.2056/", False),
        ("http://8.8.8.8./", False),
        ("http://%38.8.8.8/", False),
        ("http://８.８.８.８/", False),
        ("http://[::ffff:808:808]/", False),
        ("http://[2606:4700:4700::1111%25en0]/", False),
    ],
)
def test_other_ip_forms_use_the_same_policy(url: str, blocked: bool) -> None:
    if blocked:
        with pytest.raises(ValueError, match="^Non-public IP addresses are blocked\\.$"):
            validate_url(url)
    else:
        validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://safe.test/",
        "http://localhost/",
        "http://LOCALHOST./",
        "http://sub.localhost/",
        "http://sub.localhost./",
        "http://printer/",
        "http://private.test/",
        "http://127.0.0.1.test/",
        "https://safe.test./",
        "https://xn--bcher-kva.test/",
        "https://bücher.test/",
        "http://safe。test/",
    ],
)
def test_hostnames_pass_without_dns_or_target_connections(url: str) -> None:
    validate_url(url)


@pytest.mark.parametrize(("host", "blocked"), [("8.8.8.8", False), ("127.0.0.1", True)])
@pytest.mark.parametrize(
    "template",
    [
        "https://user:password@{host}:8443/path?q=1#fragment",
        "ftp://{host}:21/path",
        "ws://{host}:8080/path",
        "http://{host}/café?next=http%3A%2F%2F127.0.0.1",
        "https://{host}/private?user=name@localhost",
    ],
)
def test_other_url_parts_do_not_change_the_ip_policy(host: str, blocked: bool, template: str) -> None:
    url = template.format(host=host)
    if blocked:
        with pytest.raises(ValueError, match="^Non-public IP addresses are blocked\\.$"):
            validate_url(url)
    else:
        validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://user-secret:password-secret@[::1/?token=query-secret",
        f"http://user-secret:password-secret@{'a' * 64}.test/?token=query-secret",
    ],
)
def test_host_parser_errors_do_not_expose_url_secrets(url: str) -> None:
    with pytest.raises(ValueError, match="^Invalid URL host\\.$") as error:
        validate_url(url)
    assert all(value not in str(error.value) for value in (url, "user-secret", "password-secret", "query-secret"))


def test_ip_error_does_not_expose_url_secrets() -> None:
    with pytest.raises(ValueError) as error:
        validate_url("http://user:password@127.0.0.1/private?token=secret")
    assert all(value not in str(error.value) for value in ("password", "private", "secret"))
