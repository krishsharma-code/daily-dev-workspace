# cookie-kit

Dependency-free cookie parsing, serialization, expiry and request matching,
following RFC 6265. It runs unchanged in the browser and in Node because it
never touches `document` or `window` — you pass strings in and get strings or
plain objects out.

```js
import {
  parseCookieHeader,
  parseSetCookie,
  serializeCookie,
  selectCookies,
  buildCookieHeader,
} from "./cookie-kit.js";

parseCookieHeader("session=abc%20123; theme=dark");
// { session: "abc 123", theme: "dark" }

serializeCookie("session", "abc 123", {
  path: "/",
  maxAge: 3600,
  sameSite: "lax",
  secure: true,
  httpOnly: true,
});
// "session=abc%20123; Path=/; Max-Age=3600; SameSite=Lax; Secure; HttpOnly"

const stored = [
  parseSetCookie("session=abc; Path=/; Secure; HttpOnly"),
  parseSetCookie("theme=dark; Path=/; Max-Age=600"),
];
buildCookieHeader(selectCookies(stored, { host: "app.example.com", path: "/", secure: true }));
// "session=abc; theme=dark"
```

## API

| Function | Purpose |
| --- | --- |
| `parseCookieHeader(header)` | Parse a `Cookie` request header into a plain object of decoded `name → value`. First duplicate wins, malformed segments are skipped. |
| `parseSetCookie(header)` | Parse one `Set-Cookie` header into a cookie record, or `null` when there is no usable `name=value` pair. |
| `serializeCookie(name, value, options)` | Build a `Set-Cookie` header value. Throws `CookieKitError` on invalid names, values or attributes. |
| `expiryTime(cookie, now)` | Epoch-ms deadline, or `null` for a session cookie. `Max-Age` wins over `Expires`. |
| `isExpired(cookie, now)` | Whether a parsed cookie has expired at `now`. Session cookies never expire. |
| `domainMatch(host, domain)` | RFC 6265 §5.1.3 domain-match. IP addresses only match themselves. |
| `pathMatch(requestPath, cookiePath)` | RFC 6265 §5.1.4 path-match. |
| `selectCookies(cookies, request)` | The cookies a browser would send to `{ host, path, secure, now }`, longest path first. |
| `buildCookieHeader(cookies)` | Join cookie records into a `Cookie` request header, percent-encoding values. |

### Cookie record

`parseSetCookie` returns:

```js
{
  name: "sid",
  value: "abc 1",          // percent-decoded, quotes stripped
  path: "/app",            // or null
  domain: "example.com",   // or null (leading dot stripped, lowercased)
  expires: new Date(...),  // or null
  maxAge: 3600,            // seconds, may be negative; or null
  secure: false,
  httpOnly: false,
  sameSite: "Lax",         // "Strict" | "Lax" | "None" | null
  partitioned: false,
  priority: null,          // "Low" | "Medium" | "High" | null
  extensions: [],          // [{ name, value }] for unrecognised attributes
}
```

### `serializeCookie` options

| Option | Meaning |
| --- | --- |
| `path` | Must start with `/` and contain no control characters or `;`. |
| `domain` | Lowercased; a leading dot is stripped. |
| `expires` | `Date`, epoch-ms number, or a string `Date` can parse. |
| `maxAge` | Seconds; truncated to an integer (negative values allowed). |
| `sameSite` | `"strict"`, `"lax"` or `"none"` (any casing). `None` requires `secure`. |
| `priority` | `"low"`, `"medium"` or `"high"` (any casing). |
| `secure`, `httpOnly`, `partitioned` | Booleans, emitted as bare flags. |
| `encode` | Default `true`: the value is percent-encoded. Set `false` to send it verbatim (it must then consist of cookie-octets only). |

## Semantics worth knowing

- **Encoding round-trips.** `serializeCookie` percent-encodes values by default
  and both parsers percent-decode them (tolerantly: invalid encoding is kept as
  written). Quoted values such as `"a b"` are unquoted on parse.
- **Prefixes are enforced.** `__Secure-` names require `secure: true`; `__Host-`
  names require `secure: true`, `path: "/"` and no `domain`.
- **First duplicate wins.** In a `Cookie` header, repeated names keep the first
  value (RFC 6265 §5.4), so a more specific cookie cannot be shadowed by a later
  one.
- **`__proto__` is safe.** `parseCookieHeader` writes every key as an own
  property, so a cookie named `__proto__` cannot pollute prototypes.
- **Unknown Set-Cookie attributes** are preserved in `extensions`; known
  attributes with invalid values (e.g. `SameSite=maybe`, `Path=relative`) are
  ignored and left `null`/`false`.
- **`selectCookies` order** matches browsers: longer paths first, stable for
  equal lengths.
- **No public-suffix list.** `domainMatch` checks the suffix rule only; a host
  such as `co.uk` will match a cookie domain of `co.uk`. Validate the cookie
  domain yourself when it comes from an untrusted source.

## Try it

Open `index.html` in a browser for an interactive parser, builder and request
matcher.

## Run the tests

```bash
cd web-frontend/cookie-kit
node --test
```

Requires Node 18 or newer (uses the built-in test runner).
