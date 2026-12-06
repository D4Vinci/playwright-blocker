from urllib.parse import unquote, urlsplit

from netaddr import INET_ATON, AddrFormatError, IPAddress, IPNetwork

_BLOCKED_NETWORKS = (IPNetwork("fec0::/10"), IPNetwork("3fff::/20"))


def validate_url(url: str) -> None:
    try:
        host = urlsplit(url.replace("\\", "/")).hostname or ""
        host = unquote(host).encode("idna").decode("ascii").rstrip(".").split("%", 1)[0]
        address = IPAddress(host, flags=INET_ATON).to_canonical()
    except AddrFormatError:
        return
    except ValueError:
        raise ValueError("Invalid URL host.") from None
    if (
        not address.is_global()
        or address.is_multicast()
        or (address.version == 6 and address.is_reserved())
        or any(address in network for network in _BLOCKED_NETWORKS)
    ):
        raise ValueError("Non-public IP addresses are blocked.")
