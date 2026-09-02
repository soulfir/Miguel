"""SSRF protection for Miguel's web-fetching tools.

Blocks requests to internal/private IP ranges to prevent
Server-Side Request Forgery attacks. Applied to all tools
that make HTTP requests.
"""

import ipaddress
import socket
from urllib.parse import urlparse
from typing import Optional

# Private/internal IP ranges to block
BLOCKED_RANGES = [
    ipaddress.ip_network("127.0.0.0/8"),       # Loopback
    ipaddress.ip_network("10.0.0.0/8"),         # Private Class A
    ipaddress.ip_network("172.16.0.0/12"),      # Private Class B
    ipaddress.ip_network("192.168.0.0/16"),     # Private Class C
    ipaddress.ip_network("169.254.0.0/16"),     # Link-local
    ipaddress.ip_network("::1/128"),            # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),           # IPv6 private
    ipaddress.ip_network("fe80::/10"),          # IPv6 link-local
]

# Allowed internal hosts (override blocking for specific hosts)
ALLOWED_HOSTS = {
    "host.docker.internal",  # Docker host access
}

# Blocked hostnames
BLOCKED_HOSTNAMES = {
    "metadata.google.internal",
    "169.254.169.254",  # Cloud metadata endpoints
}


def validate_url(url: str) -> tuple[bool, str]:
    """Validate a URL for SSRF safety.

    Args:
        url: The URL to validate.

    Returns:
        Tuple of (is_safe, error_message). error_message is empty if safe.
    """
    try:
        parsed = urlparse(url)
    except Exception:
        return False, "Invalid URL format."

    if not parsed.scheme:
        return False, "URL must include a scheme (http:// or https://)."

    if parsed.scheme not in ("http", "https"):
        return False, f"Blocked scheme: {parsed.scheme}. Only http/https allowed."

    hostname = parsed.hostname
    if not hostname:
        return False, "URL must include a hostname."

    # Check allowed hosts first (bypass blocking)
    if hostname in ALLOWED_HOSTS:
        return True, ""

    # Check blocked hostnames
    if hostname in BLOCKED_HOSTNAMES:
        return False, f"Blocked hostname: {hostname} (cloud metadata endpoint)."

    # Resolve hostname and check IP
    try:
        addr_info = socket.getaddrinfo(hostname, None, socket.AF_UNSPEC)
        for family, _, _, _, sockaddr in addr_info:
            ip_str = sockaddr[0]
            ip = ipaddress.ip_address(ip_str)

            for network in BLOCKED_RANGES:
                if ip in network:
                    return False, f"Blocked: {hostname} resolves to private IP {ip_str}."
    except socket.gaierror:
        # Can't resolve — let it through (will fail at request time)
        pass

    return True, ""
