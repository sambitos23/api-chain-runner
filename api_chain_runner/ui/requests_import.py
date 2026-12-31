"""Bring requests into the Requests page, and turn a collection into a flow.

``parse_import`` reads a Postman collection (v2.x JSON), an OpenAPI 3 / Swagger 2 spec (JSON or YAML) or
one cURL command and returns plain request dicts in the shape the Requests page stores:
``{name, method, url, headers, body_mode, body, fields}``. Nothing here touches the disk or the network.

``collection_to_steps`` converts saved requests into flow steps (the ``chain:`` list of a flow YAML).
"""
from __future__ import annotations

import json
import re
import shlex
from urllib.parse import parse_qsl, quote, urlsplit

import yaml

MAX_IMPORT_CHARS = 5_000_000
MAX_IMPORTED_REQUESTS = 500
_NAME_MAX = 120


class ImportFailed(ValueError):
    """The pasted text could not be read as Postman, OpenAPI or cURL."""


def _row(key, value="", enabled=True, **extra) -> dict:
    return {"key": str(key), "value": "" if value is None else str(value), "enabled": enabled, **extra}


def _request(name, method, url, headers=None, body_mode="none", body="", fields=None, auth=None) -> dict:
    req = {"name": " ".join(str(name).split())[:_NAME_MAX] or "Untitled request", "method": method, "url": url,
           "headers": headers or [], "body_mode": body_mode, "body": body, "fields": fields or []}
    if auth:
        req["auth"] = auth
    return req


def _env_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", name.strip()) or "VAR"
    return "_" + name if name[0].isdigit() else name


# ── Detection ─────────────────────────────────────────────────────────
def parse_import(text) -> dict:
    """Return ``{kind, name, requests, warnings, variables}``. ``variables`` lists the ``${ENV:NAME}`` names
    the imported requests expect to find in the environment."""
    if not isinstance(text, str) or not text.strip():
        raise ImportFailed("Paste a Postman collection, an OpenAPI spec or a cURL command.")
    if len(text) > MAX_IMPORT_CHARS:
        raise ImportFailed("That is too large to import (5 MB at most).")
    text = text.strip().lstrip("\ufeff")
    if re.match(r"^(\$\s+)?curl(\.exe)?(\s|$)", text, re.IGNORECASE):
        return parse_curl(text)
    doc = _load_document(text)
    if isinstance(doc, dict) and isinstance(doc.get("info"), dict) and isinstance(doc.get("item"), list):
        return parse_postman(doc)
    if isinstance(doc, dict) and ("openapi" in doc or "swagger" in doc):
        return parse_openapi(doc)
    raise ImportFailed("Not recognised. Use a Postman collection (v2.x JSON), an OpenAPI/Swagger spec (JSON or YAML) or a cURL command.")


def _load_document(text: str):
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


# ── cURL ──────────────────────────────────────────────────────────────
_ANSI_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", "'": "'", '"': '"'}


def _decode_ansi_c(match: re.Match) -> str:
    """Browsers copy cURL with bash ``$'...'`` strings; shlex does not know them."""
    raw = match.group(1)
    out, i = [], 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and i + 1 < len(raw):
            nxt = raw[i + 1]
            if nxt in _ANSI_ESCAPES:
                out.append(_ANSI_ESCAPES[nxt]); i += 2; continue
            hexa = re.match(r"u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})", raw[i + 1:])
            if hexa:
                out.append(chr(int(hexa.group(1) or hexa.group(2), 16))); i += 1 + hexa.end(); continue
        out.append(ch); i += 1
    return shlex.quote("".join(out))


_CURL_SHORT = {"X": "request", "H": "header", "d": "data", "F": "form", "u": "user", "b": "cookie", "A": "user-agent",
               "e": "referer", "G": "get", "I": "head"}
_CURL_SHORT_VALUE = set("XHdFubAeoTmwcCDEKQrtyzxPU")  # short options that take a value
_CURL_LONG_VALUE = {
    "request", "header", "data", "data-raw", "data-binary", "data-ascii", "data-urlencode", "form", "form-string",
    "user", "cookie", "user-agent", "referer", "url", "output", "max-time", "connect-timeout", "proxy", "cacert",
    "cert", "key", "retry", "write-out", "json", "upload-file", "resolve", "config", "cookie-jar", "dump-header",
    "limit-rate", "oauth2-bearer", "max-redirs", "interface", "proxy-user", "retry-delay", "retry-max-time",
}


def _curl_options(tokens):
    """Yield ``(option, value)``: value is None for flags, and option is None for a bare argument (the URL)."""
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if tok.startswith("--") and len(tok) > 2:
            name, eq, inline = tok[2:].partition("=")
            val = None
            if name in _CURL_LONG_VALUE:
                val = inline if eq else (tokens[i] if i < len(tokens) else "")
                i += 0 if eq or i >= len(tokens) else 1
            yield name, val
        elif tok.startswith("-") and len(tok) > 1:
            flags = tok[1:]
            for j, c in enumerate(flags):  # -sSL is three flags; -XPOST has its value attached
                if c in _CURL_SHORT_VALUE:
                    val = flags[j + 1:] or (tokens[i] if i < len(tokens) else "")
                    i += 0 if flags[j + 1:] or i >= len(tokens) else 1
                    yield _CURL_SHORT.get(c, c), val
                    break
                yield _CURL_SHORT.get(c, c), None
        else:
            yield None, tok


def parse_curl(text: str) -> dict:
    text = re.sub(r"^\$\s+", "", text.strip())
    text = re.sub(r"\\\r?\n", " ", text)
    text = re.sub(r"\$'((?:[^'\\]|\\.)*)'", _decode_ansi_c, text)
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        raise ImportFailed(f"Could not read the cURL command: {exc}") from None
    warnings: list[str] = []
    method = url = user = cookie = bearer = agent = referer = None
    headers: list[tuple[str, str]] = []
    data: list[tuple[str, str]] = []  # (kind, value): d = --data, r = --data-raw, u = --data-urlencode
    forms: list[str] = []
    get_mode = head = digest = False
    for opt, val in _curl_options(tokens):
        if opt is None:
            url = url or val
        elif opt == "url":
            url = val
        elif opt == "request":
            method = (val or "").upper() or method
        elif opt == "header" and val:
            name, sep, value = val.partition(":")
            if sep and name.strip():
                headers.append((name.strip(), value.strip()))
            elif val.endswith(";") and val[:-1].strip():
                headers.append((val[:-1].strip(), ""))
        elif opt in ("data", "data-ascii", "data-binary") and val is not None:
            if val.startswith("@"):
                warnings.append(f"The body is read from a file ({val}); it was not imported.")
            else:
                data.append(("d", val))
        elif opt == "data-raw" and val is not None:
            data.append(("r", val))
        elif opt == "data-urlencode" and val is not None:
            data.append(("u", val))
        elif opt == "json" and val is not None:
            data.append(("r", val))
            headers += [("Content-Type", "application/json"), ("Accept", "application/json")]
        elif opt in ("form", "form-string") and val is not None:
            forms.append(val)
        elif opt == "user":
            user = val
        elif opt == "cookie":
            cookie = val
        elif opt == "user-agent":
            agent = val
        elif opt == "referer":
            referer = val
        elif opt == "oauth2-bearer":
            bearer = val
        elif opt == "digest":
            digest = True
        elif opt == "get":
            get_mode = True
        elif opt == "head":
            head = True
    if not url:
        raise ImportFailed("No URL found in the cURL command.")
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url) and not url.startswith("${"):
        url = "http://" + url
    auth = None
    if user:
        name, _, password = user.partition(":")
        auth = {"type": "digest" if digest else "basic", "username": name, "password": password}
    elif bearer:
        auth = {"type": "bearer", "token": bearer}
    if cookie and "=" in cookie:
        headers.append(("Cookie", cookie))
    if agent:
        headers.append(("User-Agent", agent))
    if referer:
        headers.append(("Referer", referer))
    ctype = next((v for k, v in headers if k.lower() == "content-type"), "")

    body_mode, body, fields = "none", "", []
    if get_mode and data:
        query = "&".join(_curl_data_text(d) for d in data)
        url += ("&" if "?" in url else "?") + query
        data = []
    if forms:
        body_mode = "form"
        for item in forms:
            key, _, value = item.partition("=")
            if value.startswith("@"):
                fields.append(_row(key, re.split(r";\s*(?:type|filename)=", value[1:])[0], type="file"))
            else:
                fields.append(_row(key, value))
        headers = [(k, v) for k, v in headers if k.lower() != "content-type"]
    elif data:
        joined = "&".join(_curl_data_text(d) for d in data)
        looks_json = joined.lstrip()[:1] in ("{", "[")
        is_form = "x-www-form-urlencoded" in ctype.lower() or (
            not ctype and not looks_json and re.match(r"^[^=&\s]+=[^&]*(&[^=&]+=[^&]*)*$", joined))
        if "json" in ctype.lower() or (looks_json and "x-www-form-urlencoded" not in ctype.lower()):
            body_mode, body = "json", joined
        elif is_form:
            body_mode = "urlencoded"
            fields = [_row(k, v) for k, v in parse_qsl(joined, keep_blank_values=True)]
            headers = [(k, v) for k, v in headers if k.lower() != "content-type"]
        else:
            body_mode, body = "json", joined
            warnings.append("The body is not JSON or form fields. The Requests page sends JSON, form-data and x-www-form-urlencoded bodies only.")
    if head:
        method = method or "HEAD"
    method = method or ("POST" if body_mode != "none" else "GET")
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        warnings.append(f"Method {method} is not supported here; imported as GET.")
        method = "GET"
    req = _request(_name_from_url(method, url), method, url, [_row(k, v) for k, v in headers], body_mode, body, fields, auth)
    return {"kind": "curl", "name": req["name"], "requests": [req], "warnings": warnings, "variables": []}


def _curl_data_text(item: tuple[str, str]) -> str:
    kind, value = item
    if kind != "u":
        return value
    name, sep, content = value.partition("=")
    if not sep:
        return quote(value, safe="")
    return (name + "=" if name else "") + quote(content, safe="")


def _name_from_url(method: str, url: str) -> str:
    try:
        parts = urlsplit(url)
        where = parts.path if parts.path not in ("", "/") else parts.netloc
    except ValueError:
        where = url
    return f"{method} {where or url}"


# ── Postman ───────────────────────────────────────────────────────────
_PM_VAR = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")


def parse_postman(doc: dict) -> dict:
    warnings: list[str] = []
    used: set[str] = set()
    values = {str(v["key"]): str(v["value"]) for v in doc.get("variable") or []
              if isinstance(v, dict) and v.get("key") and v.get("value") not in (None, "")}

    def sub(text):
        def repl(m):
            name = m.group(1)
            if name in values:
                return values[name]
            if name.startswith("$"):
                return m.group(0)  # Postman's dynamic variables have no equivalent here
            used.add(_env_name(name))
            return "${ENV:%s}" % _env_name(name)
        return _PM_VAR.sub(repl, text) if isinstance(text, str) else text

    requests: list[dict] = []

    def walk(items, prefix, inherited_auth):
        for item in items:
            if not isinstance(item, dict):
                continue
            label = str(item.get("name") or "Untitled request")
            own = item.get("auth")
            own = inherited_auth if not isinstance(own, dict) or own.get("type") == "inherit" else own
            if isinstance(item.get("item"), list):
                walk(item["item"], prefix + [label], own)
            elif isinstance(item.get("request"), dict) or isinstance(item.get("request"), str):
                if len(requests) >= MAX_IMPORTED_REQUESTS:
                    if not any("first" in w for w in warnings):
                        warnings.append(f"Only the first {MAX_IMPORTED_REQUESTS} requests were imported.")
                    return
                inner = item["request"].get("auth") if isinstance(item["request"], dict) else None
                inner = own if not isinstance(inner, dict) or inner.get("type") == "inherit" else inner
                requests.append(_postman_request(item, " / ".join(prefix + [label]), inner, sub, warnings))

    walk(doc["item"], [], doc.get("auth"))
    if not requests:
        raise ImportFailed("That Postman collection has no requests.")
    col_name = str(doc["info"].get("name") or "Imported collection")
    desc_raw = doc["info"].get("description")
    description = str(desc_raw.get("content") or "") if isinstance(desc_raw, dict) else str(desc_raw or "")
    col_auth = _postman_auth(doc.get("auth"), sub, col_name, warnings)
    col_vars = [
        _row(str(v["key"]), "" if v.get("value") is None else str(v.get("value")), not v.get("disabled"))
        for v in (doc.get("variable") or []) if isinstance(v, dict) and v.get("key")
    ]
    return {
        "kind": "postman",
        "name": col_name,
        "description": description.strip()[:1000],
        "collection_auth": col_auth,
        "collection_variables": col_vars,
        "requests": requests,
        "warnings": warnings,
        "variables": sorted(used),
    }


def _postman_request(item, name, auth, sub, warnings) -> dict:
    req = item["request"]
    if isinstance(req, str):
        return _request(name, "GET", sub(req))
    method = str(req.get("method") or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"):
        warnings.append(f"{name}: method {method} is not supported here; imported as GET.")
        method = "GET"
    url = sub(_postman_url(req.get("url")))
    headers = [_row(sub(h.get("key", "")), sub(h.get("value", "")), not h.get("disabled"))
               for h in req.get("header") or [] if isinstance(h, dict) and h.get("key")]
    auth = _postman_auth(auth, sub, name, warnings)
    body_mode, body, fields, raw_type = "none", "", [], None
    b = req.get("body") if isinstance(req.get("body"), dict) else {}
    mode = b.get("mode")
    if mode == "raw":
        raw = b.get("raw") or ""
        lang = str(((b.get("options") or {}).get("raw") or {}).get("language", "")).lower()
        ctype = next((h["value"] for h in headers if h["key"].lower() == "content-type"), "")
        if lang in ("text", "xml", "html", "javascript"):
            body_mode, body, raw_type = "raw", sub(raw), lang
        elif raw.strip() and lang != "json" and "json" not in ctype.lower() and raw.lstrip()[:1] not in ("{", "["):
            body_mode, body, raw_type = "raw", sub(raw), "text"
        else:
            body_mode, body = "json", sub(raw)
    elif mode == "urlencoded":
        body_mode = "urlencoded"
        fields = [_row(sub(f.get("key", "")), sub(f.get("value", "")), not f.get("disabled"))
                  for f in b.get("urlencoded") or [] if isinstance(f, dict) and f.get("key")]
    elif mode == "formdata":
        body_mode = "form"
        for f in b.get("formdata") or []:
            if not isinstance(f, dict) or not f.get("key"):
                continue
            if f.get("type") == "file":
                src = f.get("src")
                src = src[0] if isinstance(src, list) and src else src
                fields.append(_row(sub(f["key"]), src if isinstance(src, str) else "", not f.get("disabled"), type="file"))
            else:
                fields.append(_row(sub(f["key"]), sub(f.get("value", "")), not f.get("disabled")))
    elif mode == "graphql":
        gql = b.get("graphql") or {}
        try:
            variables = json.loads(gql.get("variables") or "{}")
        except ValueError:
            variables = {}
        body_mode, body = "json", sub(json.dumps({"query": gql.get("query", ""), "variables": variables}, indent=2))
    elif mode:
        warnings.append(f"{name}: a '{mode}' body is not supported and was left out.")
    req_out = _request(name, method, url, headers, body_mode, body, fields, auth)
    if raw_type:
        req_out["raw_type"] = raw_type
    return req_out


def _postman_url(url) -> str:
    if isinstance(url, str):
        return url
    if not isinstance(url, dict):
        return ""
    raw = url.get("raw")
    if not isinstance(raw, str) or not raw:
        host = url.get("host")
        host = ".".join(host) if isinstance(host, list) else (host or "")
        path = url.get("path")
        path = "/".join(str(p.get("value", "")) if isinstance(p, dict) else str(p) for p in path) if isinstance(path, list) else (path or "")
        raw = (f"{url['protocol']}://" if url.get("protocol") else "") + host + (f":{url['port']}" if url.get("port") else "") + ("/" + path if path else "")
    if isinstance(url.get("query"), list):  # rebuild the query so disabled parameters stay out
        base = re.split(r"[?#]", raw, maxsplit=1)[0]
        q = "&".join(f"{p['key']}={p.get('value') or ''}" for p in url["query"]
                     if isinstance(p, dict) and p.get("key") and not p.get("disabled"))
        return base + ("?" + q if q else "")
    return raw


def _postman_auth(auth, sub, name, warnings):
    """Map a Postman ``auth`` block to ours. Types with no equivalent here are reported."""
    if not isinstance(auth, dict) or auth.get("type") in (None, "noauth", "inherit"):
        return None
    kind = auth["type"]
    params = {str(p.get("key")): p.get("value") for p in auth.get(kind) or [] if isinstance(p, dict)}
    text = lambda key: sub(str(params.get(key) if params.get(key) is not None else ""))  # noqa: E731
    if kind == "bearer" and text("token"):
        return {"type": "bearer", "token": text("token")}
    if kind in ("basic", "digest") and text("username"):
        return {"type": kind, "username": text("username"), "password": text("password")}
    if kind == "apikey" and text("key"):
        return {"type": "apikey", "key": text("key"), "value": text("value"),
                "in": "query" if params.get("in") == "query" else "header"}
    if kind == "oauth2" and text("accessToken"):
        if params.get("addTokenTo") == "queryParams":
            return {"type": "apikey", "key": "access_token", "value": text("accessToken"), "in": "query"}
        return {"type": "bearer", "token": text("accessToken")}
    warnings.append(f"{name}: '{kind}' authorization is not supported here and was left out.")
    return None


# ── OpenAPI / Swagger ─────────────────────────────────────────────────
_OAS_METHODS = ("get", "put", "post", "delete", "patch", "head", "options")


def parse_openapi(doc: dict) -> dict:
    warnings: list[str] = []
    variables: set[str] = set()
    base = _openapi_base(doc, variables)
    paths = doc.get("paths")
    if not isinstance(paths, dict) or not paths:
        raise ImportFailed("That API description has no paths.")
    requests: list[dict] = []
    for path, item in paths.items():
        item = _deref(doc, item)
        if not isinstance(item, dict):
            continue
        for method in _OAS_METHODS:
            op = _deref(doc, item.get(method))
            if not isinstance(op, dict):
                continue
            if len(requests) >= MAX_IMPORTED_REQUESTS:
                warnings.append(f"Only the first {MAX_IMPORTED_REQUESTS} operations were imported.")
                break
            auth = _openapi_auth(doc, op, variables, warnings)
            requests.append(_openapi_request(doc, base, str(path), method.upper(), item, op, auth))
        else:
            continue
        break
    if not requests:
        raise ImportFailed("That API description has no operations.")
    title = (doc.get("info") or {}).get("title") if isinstance(doc.get("info"), dict) else None
    return {"kind": "openapi", "name": str(title or "Imported API"), "requests": requests,
            "warnings": warnings, "variables": sorted(variables)}


def _openapi_base(doc, variables: set) -> str:
    placeholder = "${ENV:BASE_URL}"
    if "openapi" in doc:
        servers = doc.get("servers")
        url = servers[0].get("url") if isinstance(servers, list) and servers and isinstance(servers[0], dict) else ""
        for name, spec in ((servers[0].get("variables") or {}) if url else {}).items():
            url = url.replace("{%s}" % name, str((spec or {}).get("default", "")))
        url = (url or "").rstrip("/")
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url):
            return url
        variables.add("BASE_URL")
        return placeholder + url
    host = doc.get("host")
    base_path = str(doc.get("basePath") or "").rstrip("/")
    if host:
        schemes = doc.get("schemes") or ["https"]
        return f"{schemes[0]}://{host}{base_path}"
    variables.add("BASE_URL")
    return placeholder + base_path


def _deref(doc, node, depth=0):
    while isinstance(node, dict) and isinstance(node.get("$ref"), str) and depth < 20:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return {}
        target = doc
        for part in ref[2:].split("/"):
            part = part.replace("~1", "/").replace("~0", "~")
            target = target.get(part) if isinstance(target, dict) else None
        node, depth = target, depth + 1
    return node


def _openapi_auth(doc, op, variables: set, warnings: list):
    """The first security requirement of the operation (or the API) that we can express. Secrets are not in
    a spec, so values become ``${ENV:...}`` references named after the scheme."""
    security = op["security"] if "security" in op else doc.get("security")
    if not isinstance(security, list):
        return None
    schemes = (doc.get("components") or {}).get("securitySchemes") if "openapi" in doc else doc.get("securityDefinitions")
    schemes = schemes if isinstance(schemes, dict) else {}
    for requirement in security:
        for name in requirement if isinstance(requirement, dict) else ():
            scheme = _deref(doc, schemes.get(name))
            auth = _scheme_to_auth(name, scheme if isinstance(scheme, dict) else {}, variables)
            if auth:
                return auth
            note = f"The '{name}' security scheme ({(scheme or {}).get('type', 'unknown')}) is not supported here and was left out."
            if note not in warnings:
                warnings.append(note)
    return None


def _scheme_to_auth(name: str, scheme: dict, variables: set):
    base = _env_name(name).upper()
    ref = lambda suffix: _use_env(variables, base + suffix)  # noqa: E731
    kind, http = scheme.get("type"), str(scheme.get("scheme") or "").lower()
    if kind == "http" and http == "bearer" or kind in ("oauth2", "openIdConnect"):
        return {"type": "bearer", "token": ref("_TOKEN")}
    if kind == "basic" or (kind == "http" and http in ("basic", "digest")):
        return {"type": "digest" if http == "digest" else "basic", "username": ref("_USERNAME"), "password": ref("_PASSWORD")}
    if kind == "apiKey" and scheme.get("name"):
        place = scheme.get("in") if scheme.get("in") in ("header", "query", "cookie") else "header"
        return {"type": "apikey", "key": str(scheme["name"]), "value": ref(""), "in": place}
    return None


def _use_env(variables: set, name: str) -> str:
    variables.add(name)
    return "${ENV:%s}" % name


def _openapi_request(doc, base, path, method, path_item, op, auth=None) -> dict:
    params: dict[tuple, dict] = {}
    for p in list(path_item.get("parameters") or []) + list(op.get("parameters") or []):
        p = _deref(doc, p)
        if isinstance(p, dict) and p.get("name"):
            params[(p.get("in"), p["name"])] = p
    query = [p for (where, _), p in params.items() if where == "query" and p.get("required")]
    url = base + path
    for p in params.values():
        if p.get("in") == "path":
            example = _param_example(doc, p)
            if example is not None:
                url = url.replace("{%s}" % p["name"], quote(str(example), safe=""))
    if query:
        url += "?" + "&".join(f"{p['name']}={_param_example(doc, p) if _param_example(doc, p) is not None else ''}" for p in query)
    headers = [_row(p["name"], _param_example(doc, p) or "") for (where, _), p in params.items()
               if where == "header" and p.get("required")]
    name = op.get("summary") or op.get("operationId") or f"{method} {path}"
    body_mode, body, fields = "none", "", []
    if "openapi" in doc:
        body_mode, body, fields = _openapi3_body(doc, _deref(doc, op.get("requestBody")))
    else:
        body_mode, body, fields = _swagger2_body(doc, op, list(params.values()))
    return _request(name, method, url, headers, body_mode, body, fields, auth)


def _param_example(doc, p):
    value = _raw_param_example(doc, p)
    return ("true" if value else "false") if isinstance(value, bool) else value


def _raw_param_example(doc, p):
    for key in ("example", "default"):
        if p.get(key) is not None:
            return p[key]
    schema = _deref(doc, p.get("schema")) if isinstance(p.get("schema"), dict) else p
    if isinstance(schema, dict):
        if schema.get("example") is not None:
            return schema["example"]
        if schema.get("default") is not None:
            return schema["default"]
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            return schema["enum"][0]
    return None


def _openapi3_body(doc, rb):
    content = rb.get("content") if isinstance(rb, dict) else None
    if not isinstance(content, dict) or not content:
        return "none", "", []
    pick = lambda pred: next((m for m in content if pred(m.lower())), None)  # noqa: E731
    media = pick(lambda m: m == "application/json") or pick(lambda m: "json" in m)
    if media:
        spec = content[media] if isinstance(content[media], dict) else {}
        example = spec.get("example")
        if example is None and isinstance(spec.get("examples"), dict) and spec["examples"]:
            first = _deref(doc, next(iter(spec["examples"].values())))
            example = first.get("value") if isinstance(first, dict) else None
        if example is None:
            example = _schema_example(doc, spec.get("schema"))
        return "json", json.dumps(example, indent=2, ensure_ascii=False), []
    media = pick(lambda m: m.startswith("multipart/")) or pick(lambda m: "x-www-form-urlencoded" in m)
    if media:
        spec = content[media] if isinstance(content[media], dict) else {}
        return _schema_fields(doc, spec.get("schema"), media.lower().startswith("multipart/"))
    return "none", "", []


def _schema_fields(doc, schema, multipart: bool):
    schema = _merge_all_of(doc, _deref(doc, schema))
    fields = []
    for key, sub in ((schema or {}).get("properties") or {}).items():
        sub = _deref(doc, sub) or {}
        if multipart and (sub.get("format") == "binary" or sub.get("type") == "file"):
            fields.append(_row(key, "", type="file"))
        else:
            example = _schema_example(doc, sub)
            fields.append(_row(key, "" if example is None or isinstance(example, (dict, list)) else example))
    return ("form" if multipart else "urlencoded"), "", fields


def _swagger2_body(doc, op, params):
    consumes = op.get("consumes") or doc.get("consumes") or []
    for p in params:
        if p.get("in") == "body":
            return "json", json.dumps(_schema_example(doc, p.get("schema")), indent=2, ensure_ascii=False), []
    form = [p for p in params if p.get("in") == "formData"]
    if form:
        multipart = any(p.get("type") == "file" for p in form) or any("multipart" in c for c in consumes)
        fields = [_row(p["name"], "", type="file") if p.get("type") == "file"
                  else _row(p["name"], _param_example(doc, p) if _param_example(doc, p) is not None else "") for p in form]
        return ("form" if multipart else "urlencoded"), "", fields
    return "none", "", []


_FORMAT_EXAMPLES = {"date-time": "2024-01-01T00:00:00Z", "date": "2024-01-01", "email": "user@example.com",
                    "uuid": "00000000-0000-0000-0000-000000000000", "uri": "https://example.com", "password": "string"}


def _merge_all_of(doc, schema):
    schema = _deref(doc, schema)
    if isinstance(schema, dict) and isinstance(schema.get("allOf"), list):
        merged: dict = {k: v for k, v in schema.items() if k != "allOf"}
        props = dict(merged.get("properties") or {})
        for part in schema["allOf"]:
            part = _merge_all_of(doc, part) or {}
            props.update(part.get("properties") or {})
            for k, v in part.items():
                merged.setdefault(k, v)
        merged["properties"] = props
        return merged
    return schema


def _schema_example(doc, schema, depth=0):
    schema = _merge_all_of(doc, schema)
    if not isinstance(schema, dict) or depth > 6:
        return None
    for key in ("example", "default"):
        if schema.get(key) is not None:
            return schema[key]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]
    for key in ("oneOf", "anyOf"):
        if isinstance(schema.get(key), list) and schema[key]:
            return _schema_example(doc, schema[key][0], depth + 1)
    kind = schema.get("type") or ("object" if "properties" in schema else None)
    if kind == "object":
        return {k: _schema_example(doc, v, depth + 1) for k, v in (schema.get("properties") or {}).items()}
    if kind == "array":
        item = _schema_example(doc, schema.get("items"), depth + 1)
        return [] if item is None else [item]
    if kind == "integer" or kind == "number":
        return 0
    if kind == "boolean":
        return False
    if kind == "string":
        return _FORMAT_EXAMPLES.get(schema.get("format"), "string")
    return None


# ── Collection -> flow ────────────────────────────────────────────────
def collection_to_steps(requests: list[dict], *, collection_auth: dict | None = None,
                        collection_headers: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """Turn saved requests into flow steps, in order. Returns ``(steps, warnings)``."""
    steps, warnings, seen = [], [], set()
    for req in requests:
        if not str(req.get("url", "")).strip():
            warnings.append(f"{req.get('name') or 'A request'}: no URL, so it was left out.")
            continue
        step, notes = request_to_step(req, collection_auth=collection_auth, collection_headers=collection_headers)
        base, n = step["name"], 2
        while step["name"] in seen:
            step["name"] = f"{base}_{n}"
            n += 1
        seen.add(step["name"])
        steps.append(step)
        warnings += [f"{req.get('name') or step['name']}: {note}" for note in notes]
    return steps, warnings


def step_name(name: str) -> str:
    """Step names are used in ``${step.key}`` references, so keep them to letters, digits and underscores."""
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", name or "").strip("_")[:60]
    return cleaned or "request"


def request_to_step(req: dict, *, collection_auth: dict | None = None,
                    collection_headers: list[dict] | None = None) -> tuple[dict, list[str]]:
    notes: list[str] = []
    merged_headers: dict[str, str] = {}
    for h in list(collection_headers or []) + list(req.get("headers", [])):
        if h.get("enabled", True) and h.get("key", "").strip():
            merged_headers[h["key"].strip()] = h["value"]
    step: dict = {"name": step_name(req.get("name")), "url": req["url"], "method": req["method"],
                  "headers": merged_headers}
    auth = req.get("auth")
    if isinstance(auth, dict) and auth.get("type") == "inherit":
        auth = collection_auth
    if auth:
        step["auth"] = dict(auth)
    mode = req.get("body_mode", "none")
    if mode == "json" and str(req.get("body", "")).strip():
        try:
            step["payload"] = json.loads(req["body"])
        except ValueError:
            notes.append("the JSON body is not valid JSON, so the step has no payload. Fix it in the flow editor.")
    elif mode == "raw" and str(req.get("body", "")).strip():
        notes.append("raw text bodies are not supported in flow YAML; copy the body manually if needed.")
    elif mode in ("form", "urlencoded"):
        payload, files = {}, {}
        for f in req.get("fields", []):
            key = f["key"].strip()
            if not f.get("enabled", True) or not key:
                continue
            if f.get("type") == "file":
                path = f["value"].strip()
                if not path:
                    notes.append(f"the file for '{key}' was picked in the browser and has no path, so it was left out.")
                    continue
                if key in files:
                    files[key] = (files[key] if isinstance(files[key], list) else [files[key]]) + [path]
                else:
                    files[key] = path
            else:
                payload[key] = f["value"]
        if payload:
            step["payload"] = payload
        if files:
            step["files"] = files
        if payload or files:
            step["body_type"] = mode
    return step, notes


# ── Collection -> Postman v2.1 ────────────────────────────────────────
_ENV_TO_PM = re.compile(r"\$\{ENV:([A-Za-z_][A-Za-z0-9_]*)\}")


def _to_pm_vars(value):
    if isinstance(value, str):
        return _ENV_TO_PM.sub(r"{{\1}}", value)
    return value


def _auth_to_postman(auth: dict | None) -> dict | None:
    if not isinstance(auth, dict) or not auth.get("type"):
        return None
    kind = auth["type"]
    if kind == "inherit":
        return None
    if kind == "bearer":
        return {"type": "bearer", "bearer": [{"key": "token", "value": _to_pm_vars(auth.get("token", "")), "type": "string"}]}
    if kind in ("basic", "digest"):
        return {
            "type": kind,
            kind: [
                {"key": "username", "value": _to_pm_vars(auth.get("username", "")), "type": "string"},
                {"key": "password", "value": _to_pm_vars(auth.get("password", "")), "type": "string"},
            ],
        }
    if kind == "apikey":
        return {
            "type": "apikey",
            "apikey": [
                {"key": "key", "value": _to_pm_vars(auth.get("key", "")), "type": "string"},
                {"key": "value", "value": _to_pm_vars(auth.get("value", "")), "type": "string"},
                {"key": "in", "value": auth.get("in") or "header", "type": "string"},
            ],
        }
    return None


def _url_to_postman(raw_url: str, params: list[dict] | None = None) -> dict:
    raw = _to_pm_vars(raw_url or "")
    query = []
    if params:
        for p in params:
            if p.get("key"):
                query.append({"key": _to_pm_vars(p["key"]), "value": _to_pm_vars(p.get("value", "")),
                              "disabled": p.get("enabled") is False})
    else:
        parsed = urlsplit(raw)
        if parsed.query:
            for k, v in parse_qsl(parsed.query, keep_blank_values=True):
                query.append({"key": k, "value": v})
    out: dict = {"raw": raw}
    if query:
        out["query"] = query
    return out


def export_collection_postman(col: dict) -> dict:
    """Export a saved collection as a Postman Collection v2.1.0 JSON dict."""
    doc: dict = {
        "info": {
            "name": col.get("name") or "Exported collection",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [],
    }
    if col.get("description"):
        doc["info"]["description"] = col["description"]
    col_auth = _auth_to_postman(col.get("auth"))
    if col_auth:
        doc["auth"] = col_auth
    if col.get("variables"):
        doc["variable"] = [
            {"key": v["key"], "value": _to_pm_vars(v.get("value", "")), "disabled": v.get("enabled") is False}
            for v in col["variables"] if v.get("key")
        ]
    for r in col.get("requests", []):
        pm_req: dict = {
            "method": r.get("method", "GET"),
            "header": [
                {"key": _to_pm_vars(h["key"]), "value": _to_pm_vars(h.get("value", "")),
                 "disabled": h.get("enabled") is False}
                for h in r.get("headers", []) if h.get("key")
            ],
            "url": _url_to_postman(r.get("url", ""), r.get("params")),
        }
        req_auth = r.get("auth")
        if isinstance(req_auth, dict) and req_auth.get("type") != "inherit":
            converted = _auth_to_postman(req_auth)
            if converted:
                pm_req["auth"] = converted
        elif not req_auth and col_auth:
            pm_req["auth"] = {"type": "noauth"}
        mode = r.get("body_mode", "none")
        if mode == "json":
            pm_req["body"] = {
                "mode": "raw",
                "raw": _to_pm_vars(r.get("body", "")),
                "options": {"raw": {"language": "json"}},
            }
        elif mode == "raw":
            pm_req["body"] = {
                "mode": "raw",
                "raw": _to_pm_vars(r.get("body", "")),
                "options": {"raw": {"language": r.get("raw_type", "text")}},
            }
        elif mode == "urlencoded":
            pm_req["body"] = {
                "mode": "urlencoded",
                "urlencoded": [
                    {"key": _to_pm_vars(f["key"]), "value": _to_pm_vars(f.get("value", "")),
                     "disabled": f.get("enabled") is False, "type": "text"}
                    for f in r.get("fields", []) if f.get("key")
                ],
            }
        elif mode == "form":
            formdata = []
            for f in r.get("fields", []):
                if not f.get("key"):
                    continue
                if f.get("type") == "file":
                    formdata.append({"key": _to_pm_vars(f["key"]), "src": f.get("value") or f.get("file_name") or "",
                                     "disabled": f.get("enabled") is False, "type": "file"})
                else:
                    formdata.append({"key": _to_pm_vars(f["key"]), "value": _to_pm_vars(f.get("value", "")),
                                     "disabled": f.get("enabled") is False, "type": "text"})
            pm_req["body"] = {"mode": "formdata", "formdata": formdata}
        doc["item"].append({"name": r.get("name") or "Untitled request", "request": pm_req})
    return doc
