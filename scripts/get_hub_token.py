#!/usr/bin/env python3
"""Fetch a Red Hat Automation Hub offline token from sso.redhat.com.

Replays the console.redhat.com "Connect to Hub" login flow:
  1. OIDC authorization request (client cloud-services, scope offline_access)
  2. Submit the Keycloak login form(s) with username / password
  3. Capture the authorization code from the redirect fragment
  4. Exchange the code at the token endpoint; the refresh_token is the offline token

Credentials: -u/RH_USERNAME and RH_PASSWORD, otherwise prompted (password via
getpass, never on the command line). Standard library only; works the same on
macOS, Linux and Windows. HTTP(S)_PROXY env vars are honoured automatically.

Usage:
  python get_hub_token.py                      # prints just the token on stdout
  TOKEN=$(python get_hub_token.py -u me)       # prompts on stderr, captures token
  pass show rh | python get_hub_token.py -u me --password-stdin
"""
import argparse
import getpass
import http.cookiejar
import json
import os
import secrets
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

REALM = "https://sso.redhat.com/auth/realms/redhat-external/protocol/openid-connect"
CLIENT_ID = "cloud-services"
REDIRECT_BASE = "https://console.redhat.com/ansible/automation-hub/token"
SCOPE = "openid api.console api.ask_red_hat api.graphql offline_access"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class _FormParser(HTMLParser):
    """Collects forms as {'action': str, 'fields': {name: value}}."""

    def __init__(self):
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self.forms.append({"action": a.get("action", ""), "fields": {}})
        elif tag == "input" and self.forms and a.get("name"):
            self.forms[-1]["fields"][a["name"]] = a.get("value") or ""


_opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), _NoRedirect)


def fetch(url, data=None, stop_prefix=None):
    """GET/POST, following redirects by hand.

    Returns (final_url, body). A redirect into stop_prefix is returned as-is
    (fragment intact) without being requested.
    """
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    for _ in range(15):
        if stop_prefix and url.startswith(stop_prefix):
            return url, ""
        try:
            return url, _opener.open(urllib.request.Request(url, body), timeout=30
                                     ).read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            url, body = urllib.parse.urljoin(url, e.headers["Location"]), None
    raise RuntimeError("Too many redirects")


def get_offline_token(username, password):
    state = secrets.token_hex(16)
    # SSO rejects a bare redirect URI (HTTP 400); the UI's ?noauth=<hex> form works.
    redirect_uri = f"{REDIRECT_BASE}?noauth={secrets.token_hex(16)}"
    url, html = fetch(f"{REALM}/auth?" + urllib.parse.urlencode({
        "client_id": CLIENT_ID,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "response_mode": "fragment",
    }), stop_prefix=REDIRECT_BASE)

    # The login page's username step is client-side JS; the form with a password
    # field posts username + password together.
    p = _FormParser()
    p.feed(html)
    form = next((f for f in p.forms if "password" in f["fields"]), None)
    if not form:
        raise RuntimeError("No login form found on SSO page")
    url, html = fetch(urllib.parse.urljoin(url, form["action"]),
                      {**form["fields"], "username": username, "password": password},
                      stop_prefix=REDIRECT_BASE)
    if not url.startswith(REDIRECT_BASE):
        raise RuntimeError("Login failed (bad credentials, or MFA/captcha/terms page)")

    frag = urllib.parse.parse_qs(urllib.parse.urlsplit(url).fragment)
    if frag.get("state", [None])[0] != state or "code" not in frag:
        raise RuntimeError(f"Bad authorization response (keys: {sorted(frag)}; "
                           f"error: {frag.get('error_description', frag.get('error', ['n/a']))[0]})")

    _, resp = fetch(f"{REALM}/token", {
        "grant_type": "authorization_code",
        "client_id": CLIENT_ID,
        "code": frag["code"][0],
        "redirect_uri": redirect_uri,
    })
    return json.loads(resp)["refresh_token"]


WARNING = """\
WARNING: generating a new offline token will invalidate any tokens previously
created in the Red Hat Console Automation Hub. Anything using an old token
(ansible.cfg, hub configs, CI jobs, EE/collection syncs) will stop working
until updated with the new one."""


def _prompt(label):
    # Prompts go to stderr so `TOKEN=$(get_hub_token.py)` captures only the token.
    print(label, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().rstrip("\r\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-u", "--username", default=os.environ.get("RH_USERNAME"),
                    help="Red Hat login (default: $RH_USERNAME, else prompt)")
    ap.add_argument("--password-stdin", action="store_true",
                    help="read the password from stdin (for piping from a secret store)")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="skip the confirmation prompt (required with --password-stdin)")
    args = ap.parse_args()

    if not args.yes:
        if args.password_stdin:
            sys.exit("--password-stdin needs --yes (stdin is used for the password).")
        print(WARNING, file=sys.stderr)
        if _prompt("Continue? [y/N]: ").strip().lower() not in ("y", "yes"):
            sys.exit("Aborted.")

    if args.password_stdin and not args.username:
        sys.exit("--password-stdin needs a username via -u or $RH_USERNAME.")

    try:
        username = args.username or _prompt("Red Hat username: ")
        if args.password_stdin:
            password = sys.stdin.readline().rstrip("\r\n")
        else:
            password = os.environ.get("RH_PASSWORD") or getpass.getpass("Password: ")
        print(get_offline_token(username, password))
    except KeyboardInterrupt:
        sys.exit(130)
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code} from {e.url}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        hint = ""
        if isinstance(e.reason, ssl.SSLError):
            hint = ("\nTLS verification failed. On macOS python.org builds run "
                    "'Install Certificates.command'; behind a corporate proxy set "
                    "SSL_CERT_FILE to your CA bundle.")
        print(f"Network error: {e.reason}{hint}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
