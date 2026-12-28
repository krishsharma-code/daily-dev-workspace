/**
 * cookie-kit — dependency-free cookie parsing, serialization, expiry and
 * request matching, following RFC 6265.
 *
 * Runs unchanged in the browser and in Node: nothing here touches `document`,
 * `window` or any other host object. Pass strings in, get strings or plain
 * objects out.
 *
 * Values are percent-encoded when serialized (unless `encode: false` is
 * passed) and decoded when parsed, so `serializeCookie` and the parsers
 * round-trip a value such as "hello world" without surprises.
 */

/** Base error for every argument problem cookie-kit rejects on its own. */
export class CookieKitError extends Error {
  constructor(message) {
    super(message);
    this.name = "CookieKitError";
  }
}

// RFC 2616 token — the only characters RFC 6265 allows in a cookie name.
const TOKEN_RE = /^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$/;

// RFC 6265 cookie-octet: printable US-ASCII except space, DQUOTE, comma,
// semicolon and backslash.
const COOKIE_OCTET_RE = /^[\x21\x23-\x2B\x2D-\x3A\x3C-\x5B\x5D-\x7E]*$/;

const DOMAIN_RE = /^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*$/i;

const SAME_SITE = { strict: "Strict", lax: "Lax", none: "None" };
const PRIORITY = { low: "Low", medium: "Medium", high: "High" };

function isToken(value) {
  return typeof value === "string" && TOKEN_RE.test(value);
}

/** Strip surrounding double quotes, then percent-decode without throwing. */
function decodeValue(raw) {
  let value = raw.trim();
  if (value.length >= 2 && value.startsWith('"') && value.endsWith('"')) {
    value = value.slice(1, -1);
  }
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function isIpAddress(host) {
  if (host.includes(":")) return true; // IPv6 (with or without brackets)
  return /^\d{1,3}(\.\d{1,3}){3}$/.test(host);
}

function toTime(value) {
  if (value instanceof Date) return value.getTime();
  return new Date(value).getTime();
}

/**
 * Parse a `Cookie` request header ("a=1; b=2") into a plain object.
 *
 * - Segments without `=` and segments with an invalid name are skipped.
 * - When a name repeats, the first occurrence wins (RFC 6265 §5.4).
 * - Values are percent-decoded; a value that is not valid percent-encoding
 *   is kept as written.
 * - `__proto__` is written as an own property, never through the prototype.
 */
export function parseCookieHeader(header) {
  if (typeof header !== "string") {
    throw new TypeError("parseCookieHeader expects a string");
  }
  const cookies = {};
  for (const segment of header.split(";")) {
    const eq = segment.indexOf("=");
    if (eq === -1) continue;
    const name = segment.slice(0, eq).trim();
    if (!isToken(name)) continue;
    if (Object.prototype.hasOwnProperty.call(cookies, name)) continue;
    Object.defineProperty(cookies, name, {
      value: decodeValue(segment.slice(eq + 1)),
      enumerable: true,
      writable: true,
      configurable: true,
    });
  }
  return cookies;
}

/**
 * Parse one `Set-Cookie` header into a cookie record, or `null` when the
 * header has no usable `name=value` pair.
 *
 * Attribute names are case-insensitive. Unknown attributes are kept in
 * `extensions` as `{ name, value }` pairs (lowercased name, raw value).
 * `maxAge` is in seconds and may be negative; `expires` is a `Date`.
 */
export function parseSetCookie(header) {
  if (typeof header !== "string") {
    throw new TypeError("parseSetCookie expects a string");
  }
  const parts = header.split(";");
  const first = parts.shift();
  const eq = first.indexOf("=");
  if (eq === -1) return null;

  const name = first.slice(0, eq).trim();
  if (!isToken(name)) return null;

  const cookie = {
    name,
    value: decodeValue(first.slice(eq + 1)),
    path: null,
    domain: null,
    expires: null,
    maxAge: null,
    secure: false,
    httpOnly: false,
    sameSite: null,
    partitioned: false,
    priority: null,
    extensions: [],
  };

  for (const raw of parts) {
    const attr = raw.trim();
    if (!attr) continue;
    const i = attr.indexOf("=");
    const attrName = (i === -1 ? attr : attr.slice(0, i)).trim().toLowerCase();
    const attrValue = i === -1 ? "" : attr.slice(i + 1).trim();
    if (!attrName) continue;

    switch (attrName) {
      case "path":
        if (attrValue.startsWith("/")) cookie.path = attrValue;
        break;
      case "domain": {
        let domain = attrValue.toLowerCase();
        if (domain.startsWith(".")) domain = domain.slice(1);
        if (domain) cookie.domain = domain;
        break;
      }
      case "expires": {
        const time = Date.parse(attrValue);
        if (!Number.isNaN(time)) cookie.expires = new Date(time);
        break;
      }
      case "max-age":
        if (/^-?\d+$/.test(attrValue)) cookie.maxAge = Number(attrValue);
        break;
      case "secure":
        cookie.secure = true;
        break;
      case "httponly":
        cookie.httpOnly = true;
        break;
      case "partitioned":
        cookie.partitioned = true;
        break;
      case "samesite": {
        const sameSite = SAME_SITE[attrValue.toLowerCase()];
        if (sameSite) cookie.sameSite = sameSite;
        break;
      }
      case "priority": {
        const priority = PRIORITY[attrValue.toLowerCase()];
        if (priority) cookie.priority = priority;
        break;
      }
      default:
        cookie.extensions.push({ name: attrName, value: attrValue });
    }
  }
  return cookie;
}

/**
 * Serialize a cookie into a `Set-Cookie` header value.
 *
 * @param {string} name  cookie name (RFC 2616 token)
 * @param {string} value cookie value; percent-encoded unless `encode: false`
 * @param {object} [options]
 * @param {string}  [options.path]        must start with "/"
 * @param {string}  [options.domain]      leading dot is stripped, lowercased
 * @param {Date|number|string} [options.expires]
 * @param {number}  [options.maxAge]      seconds; truncated to an integer
 * @param {"strict"|"lax"|"none"|"Strict"|"Lax"|"None"} [options.sameSite]
 * @param {"low"|"medium"|"high"|"Low"|"Medium"|"High"} [options.priority]
 * @param {boolean} [options.secure]
 * @param {boolean} [options.httpOnly]
 * @param {boolean} [options.partitioned]
 * @param {boolean} [options.encode=true] set false to send the value verbatim
 * @returns {string}
 */
export function serializeCookie(name, value, options = {}) {
  if (!isToken(name)) {
    throw new CookieKitError(`invalid cookie name: ${JSON.stringify(name)}`);
  }
  const secure = Boolean(options.secure);

  // Prefix rules (RFC 6265bis §4.1.3): enforced by browsers, so catch them here.
  if (name.startsWith("__Secure-") && !secure) {
    throw new CookieKitError(`"${name}" cookies require the Secure attribute`);
  }
  if (name.startsWith("__Host-")) {
    if (!secure) {
      throw new CookieKitError(`"${name}" cookies require the Secure attribute`);
    }
    if (options.domain != null) {
      throw new CookieKitError(`"${name}" cookies must not set a Domain attribute`);
    }
    if (options.path !== "/") {
      throw new CookieKitError(`"${name}" cookies require Path=/`);
    }
  }

  let encoded = String(value ?? "");
  if (options.encode !== false) {
    encoded = encodeURIComponent(encoded);
  }
  if (!COOKIE_OCTET_RE.test(encoded)) {
    throw new CookieKitError(
      "cookie value contains characters that are not allowed in a cookie-octet",
    );
  }

  let header = `${name}=${encoded}`;

  if (options.path != null) {
    if (
      typeof options.path !== "string" ||
      !options.path.startsWith("/") ||
      /[;\x00-\x1f\x7f]/.test(options.path)
    ) {
      throw new CookieKitError('cookie path must start with "/" and contain no control characters');
    }
    header += `; Path=${options.path}`;
  }

  if (options.domain != null) {
    const domain = String(options.domain).toLowerCase().replace(/^\./, "");
    if (!DOMAIN_RE.test(domain)) {
      throw new CookieKitError(`invalid cookie domain: ${JSON.stringify(options.domain)}`);
    }
    header += `; Domain=${domain}`;
  }

  if (options.expires != null) {
    const time = toTime(options.expires);
    if (Number.isNaN(time)) {
      throw new CookieKitError(`invalid cookie expiry: ${JSON.stringify(options.expires)}`);
    }
    header += `; Expires=${new Date(time).toUTCString()}`;
  }

  if (options.maxAge != null) {
    const seconds = Math.trunc(Number(options.maxAge));
    if (!Number.isFinite(seconds)) {
      throw new CookieKitError(`invalid cookie maxAge: ${JSON.stringify(options.maxAge)}`);
    }
    header += `; Max-Age=${seconds}`;
  }

  if (options.sameSite != null) {
    const sameSite = SAME_SITE[String(options.sameSite).toLowerCase()];
    if (!sameSite) {
      throw new CookieKitError(`invalid SameSite value: ${JSON.stringify(options.sameSite)}`);
    }
    if (sameSite === "None" && !secure) {
      throw new CookieKitError("SameSite=None requires the Secure attribute");
    }
    header += `; SameSite=${sameSite}`;
  }

  if (options.priority != null) {
    const priority = PRIORITY[String(options.priority).toLowerCase()];
    if (!priority) {
      throw new CookieKitError(`invalid Priority value: ${JSON.stringify(options.priority)}`);
    }
    header += `; Priority=${priority}`;
  }

  if (secure) header += "; Secure";
  if (options.httpOnly) header += "; HttpOnly";
  if (options.partitioned) header += "; Partitioned";
  return header;
}

/**
 * When a parsed cookie stops being sent, as an epoch-ms timestamp, or `null`
 * for a session cookie. `Max-Age` takes precedence over `Expires`.
 *
 * For `maxAge` cookies the deadline is relative to `now` (the moment the
 * cookie was received), so pass the same `now` you would use for `isExpired`.
 */
export function expiryTime(cookie, now = Date.now()) {
  if (cookie.maxAge != null) {
    return now + Number(cookie.maxAge) * 1000;
  }
  if (cookie.expires != null) {
    return toTime(cookie.expires);
  }
  return null;
}

/** Whether a parsed cookie has expired at `now` (session cookies never do). */
export function isExpired(cookie, now = Date.now()) {
  const deadline = expiryTime(cookie, now);
  return deadline !== null && deadline <= now;
}

/**
 * RFC 6265 §5.1.3 domain-match: `host` equals `domain` or is a subdomain of it.
 * IP addresses only match themselves. A leading dot on `domain` is ignored.
 */
export function domainMatch(host, domain) {
  if (typeof host !== "string" || typeof domain !== "string") return false;
  const h = host.toLowerCase().replace(/\.$/, "");
  const d = domain.toLowerCase().replace(/^\./, "").replace(/\.$/, "");
  if (!h || !d) return false;
  if (h === d) return true;
  if (isIpAddress(h)) return false;
  return h.endsWith(`.${d}`);
}

/**
 * RFC 6265 §5.1.4 path-match: the cookie path is a prefix of the request path
 * and either ends with "/" or the request path continues with "/".
 */
export function pathMatch(requestPath, cookiePath = "/") {
  const rp = requestPath || "/";
  const cp = cookiePath || "/";
  if (rp === cp) return true;
  if (!rp.startsWith(cp)) return false;
  return cp.endsWith("/") || rp.charAt(cp.length) === "/";
}

/**
 * Pick the cookies that should be sent on a request and order them the way a
 * browser does: longer paths first, stable for ties.
 *
 * @param {Array<object>} cookies parsed cookie records (from parseSetCookie)
 * @param {{host: string, path?: string, secure?: boolean, now?: number}} request
 * @returns {Array<object>}
 */
export function selectCookies(cookies, request = {}) {
  const { host, path = "/", secure = false, now = Date.now() } = request;
  const selected = cookies.filter((cookie) => {
    if (cookie.secure && !secure) return false;
    if (cookie.domain != null && !domainMatch(host, cookie.domain)) return false;
    if (!pathMatch(path, cookie.path ?? "/")) return false;
    if (isExpired(cookie, now)) return false;
    return true;
  });
  return selected.sort((a, b) => (b.path ?? "/").length - (a.path ?? "/").length);
}

/** Build a `Cookie` request header from parsed cookie records. */
export function buildCookieHeader(cookies) {
  return cookies.map((cookie) => `${cookie.name}=${encodeURIComponent(cookie.value)}`).join("; ");
}
