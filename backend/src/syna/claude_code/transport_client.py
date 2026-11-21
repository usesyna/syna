"""Transport rules shared by the server and the generated local clients."""

from ipaddress import ip_address
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler


def secure_url(url):
    if "\\" in url or any(character.isspace() for character in url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if not host or parts.username is not None or parts.password is not None:
            return False
        if parts.scheme == "https":
            return True
        if parts.scheme == "http":
            return host == "localhost" or ip_address(host).is_loopback
    except ValueError:
        pass
    return False


class NoRedirect(HTTPRedirectHandler):
    """Keep requests and authorization on the configured endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None
