import test from "node:test";
import assert from "node:assert/strict";

import {
  CookieKitError,
  parseCookieHeader,
  parseSetCookie,
  serializeCookie,
  expiryTime,
  isExpired,
  domainMatch,
  pathMatch,
  selectCookies,
  buildCookieHeader,
} from "./cookie-kit.js";

test("parseCookieHeader: basic header", () => {
  const cookies = parseCookieHeader("session=abc123; theme=dark; lang=en");
  assert.deepEqual(cookies, { session: "abc123", theme: "dark", lang: "en" });
});

test("parseCookieHeader: trims whitespace around names and values", () => {
  assert.deepEqual(parseCookieHeader("  a = 1 ;b= 2;  c =3  "), { a: "1", b: "2", c: "3" });
});

test("parseCookieHeader: decodes percent-encoded values and quoted values", () => {
  assert.deepEqual(parseCookieHeader('name=hello%20world; quoted="a b"'), {
    name: "hello world",
    quoted: "a b",
  });
});

test("parseCookieHeader: keeps invalid percent-encoding as written", () => {
  assert.deepEqual(parseCookieHeader("bad=%E0%A4%A"), { bad: "%E0%A4%A" });
});

test("parseCookieHeader: skips segments without '=' or with an invalid name", () => {
  assert.deepEqual(parseCookieHeader("lonely; ok=1; bad name=2; =3; also=4"), {
    ok: "1",
    also: "4",
  });
});

test("parseCookieHeader: first duplicate wins", () => {
  assert.deepEqual(parseCookieHeader("dup=first; dup=second"), { dup: "first" });
});

test("parseCookieHeader: empty value is preserved", () => {
  assert.deepEqual(parseCookieHeader("flag=; other=1"), { flag: "", other: "1" });
});

test("parseCookieHeader: empty header gives an empty object", () => {
  assert.deepEqual(parseCookieHeader(""), {});
  assert.deepEqual(parseCookieHeader("   "), {});
});

test("parseCookieHeader: __proto__ is an own property, not prototype pollution", () => {
  const cookies = parseCookieHeader("__proto__=polluted; safe=1");
  assert.equal(Object.getPrototypeOf(cookies), Object.prototype);
  assert.equal(cookies.safe, "1");
  assert.equal(Object.prototype.polluted, undefined);
  assert.equal(Object.hasOwn(cookies, "__proto__"), true);
  assert.equal(cookies["__proto__"], "polluted");
});

test("parseCookieHeader: rejects non-string input", () => {
  assert.throws(() => parseCookieHeader(null), TypeError);
  assert.throws(() => parseCookieHeader(42), TypeError);
});

test("parseSetCookie: full set of attributes", () => {
  const cookie = parseSetCookie(
    "sid=abc%201; Path=/app; Domain=.Example.com; Expires=Wed, 21 Oct 2026 07:28:00 GMT; " +
      "Max-Age=3600; Secure; HttpOnly; SameSite=lax; Partitioned; Priority=High",
  );
  assert.equal(cookie.name, "sid");
  assert.equal(cookie.value, "abc 1");
  assert.equal(cookie.path, "/app");
  assert.equal(cookie.domain, "example.com");
  assert.equal(cookie.expires.toISOString(), "2026-10-21T07:28:00.000Z");
  assert.equal(cookie.maxAge, 3600);
  assert.equal(cookie.secure, true);
  assert.equal(cookie.httpOnly, true);
  assert.equal(cookie.sameSite, "Lax");
  assert.equal(cookie.partitioned, true);
  assert.equal(cookie.priority, "High");
  assert.deepEqual(cookie.extensions, []);
});

test("parseSetCookie: defaults for a bare name=value header", () => {
  assert.deepEqual(parseSetCookie("a=1"), {
    name: "a",
    value: "1",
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
  });
});

test("parseSetCookie: returns null without a usable name=value pair", () => {
  assert.equal(parseSetCookie("no-equals"), null);
  assert.equal(parseSetCookie("bad name=1"), null);
  assert.equal(parseSetCookie("=1"), null);
});

test("parseSetCookie: ignores malformed attribute values", () => {
  const cookie = parseSetCookie("a=1; Expires=not-a-date; Max-Age=12x; Path=relative; SameSite=maybe");
  assert.equal(cookie.expires, null);
  assert.equal(cookie.maxAge, null);
  assert.equal(cookie.path, null);
  assert.equal(cookie.sameSite, null);
});

test("parseSetCookie: accepts negative Max-Age and case-insensitive attributes", () => {
  const cookie = parseSetCookie("a=1; max-age=-1; samesite=STRICT; secure; httponly");
  assert.equal(cookie.maxAge, -1);
  assert.equal(cookie.sameSite, "Strict");
  assert.equal(cookie.secure, true);
  assert.equal(cookie.httpOnly, true);
});

test("parseSetCookie: unknown attributes land in extensions", () => {
  const cookie = parseSetCookie("a=1; Foo=Bar; Flag; Priority=Urgent");
  assert.equal(cookie.priority, null);
  assert.deepEqual(cookie.extensions, [
    { name: "foo", value: "Bar" },
    { name: "flag", value: "" },
  ]);
});

test("serializeCookie: encodes the value by default", () => {
  assert.equal(serializeCookie("name", "hello world"), "name=hello%20world");
});

test("serializeCookie: encode:false sends the value verbatim and rejects bad characters", () => {
  assert.equal(serializeCookie("name", "abc-123_~", { encode: false }), "name=abc-123_~");
  assert.throws(() => serializeCookie("name", "has space", { encode: false }), CookieKitError);
  assert.throws(() => serializeCookie("name", "has;semicolon", { encode: false }), CookieKitError);
});

test("serializeCookie: rejects invalid names", () => {
  assert.throws(() => serializeCookie("bad name", "1"), CookieKitError);
  assert.throws(() => serializeCookie("bad=name", "1"), CookieKitError);
  assert.throws(() => serializeCookie("", "1"), CookieKitError);
});

test("serializeCookie: attribute order and canonical casing", () => {
  const header = serializeCookie("sid", "abc", {
    path: "/app",
    domain: ".Example.COM",
    expires: new Date(Date.UTC(2026, 9, 21, 7, 28, 0)),
    maxAge: 3600.9,
    sameSite: "lax",
    priority: "high",
    secure: true,
    httpOnly: true,
    partitioned: true,
  });
  assert.equal(
    header,
    "sid=abc; Path=/app; Domain=example.com; Expires=Wed, 21 Oct 2026 07:28:00 GMT; " +
      "Max-Age=3600; SameSite=Lax; Priority=High; Secure; HttpOnly; Partitioned",
  );
});

test("serializeCookie: accepts string and number expiry values", () => {
  const fromString = serializeCookie("a", "1", { expires: "Wed, 21 Oct 2026 07:28:00 GMT" });
  const fromNumber = serializeCookie("a", "1", { expires: Date.UTC(2026, 9, 21, 7, 28, 0) });
  assert.equal(fromString, "a=1; Expires=Wed, 21 Oct 2026 07:28:00 GMT");
  assert.equal(fromNumber, fromString);
  assert.throws(() => serializeCookie("a", "1", { expires: "nope" }), CookieKitError);
});

test("serializeCookie: SameSite=None requires Secure", () => {
  assert.throws(() => serializeCookie("a", "1", { sameSite: "none" }), CookieKitError);
  assert.equal(
    serializeCookie("a", "1", { sameSite: "none", secure: true }),
    "a=1; SameSite=None; Secure",
  );
});

test("serializeCookie: rejects invalid attribute values", () => {
  assert.throws(() => serializeCookie("a", "1", { sameSite: "sometimes" }), CookieKitError);
  assert.throws(() => serializeCookie("a", "1", { priority: "urgent" }), CookieKitError);
  assert.throws(() => serializeCookie("a", "1", { path: "relative" }), CookieKitError);
  assert.throws(() => serializeCookie("a", "1", { path: "/a;b" }), CookieKitError);
  assert.throws(() => serializeCookie("a", "1", { domain: "bad domain" }), CookieKitError);
  assert.throws(() => serializeCookie("a", "1", { maxAge: "soon" }), CookieKitError);
});

test("serializeCookie: __Secure- prefix requires Secure", () => {
  assert.throws(() => serializeCookie("__Secure-id", "1"), CookieKitError);
  assert.equal(
    serializeCookie("__Secure-id", "1", { secure: true }),
    "__Secure-id=1; Secure",
  );
});

test("serializeCookie: __Host- prefix requires Secure, Path=/ and no Domain", () => {
  assert.throws(() => serializeCookie("__Host-id", "1", { path: "/" }), CookieKitError);
  assert.throws(() => serializeCookie("__Host-id", "1", { secure: true }), CookieKitError);
  assert.throws(
    () => serializeCookie("__Host-id", "1", { secure: true, path: "/app" }),
    CookieKitError,
  );
  assert.throws(
    () => serializeCookie("__Host-id", "1", { secure: true, path: "/", domain: "example.com" }),
    CookieKitError,
  );
  assert.equal(
    serializeCookie("__Host-id", "1", { secure: true, path: "/" }),
    "__Host-id=1; Path=/; Secure",
  );
});

test("serializeCookie: round-trips through parseSetCookie", () => {
  const header = serializeCookie("prefs", '{"theme":"dark","lang":"हिंदी"}', {
    path: "/",
    maxAge: 600,
    sameSite: "strict",
    secure: true,
    httpOnly: true,
  });
  const cookie = parseSetCookie(header);
  assert.equal(cookie.name, "prefs");
  assert.equal(cookie.value, '{"theme":"dark","lang":"हिंदी"}');
  assert.equal(cookie.path, "/");
  assert.equal(cookie.maxAge, 600);
  assert.equal(cookie.sameSite, "Strict");
  assert.equal(cookie.secure, true);
  assert.equal(cookie.httpOnly, true);
});

test("expiryTime: Max-Age wins over Expires", () => {
  const now = Date.UTC(2026, 0, 1);
  const cookie = parseSetCookie(
    "a=1; Max-Age=60; Expires=Thu, 01 Jan 1970 00:00:00 GMT",
  );
  assert.equal(expiryTime(cookie, now), now + 60_000);
});

test("expiryTime: Expires is used when there is no Max-Age", () => {
  const cookie = parseSetCookie("a=1; Expires=Wed, 21 Oct 2026 07:28:00 GMT");
  assert.equal(expiryTime(cookie, 0), Date.UTC(2026, 9, 21, 7, 28, 0));
});

test("expiryTime: session cookie has no deadline", () => {
  assert.equal(expiryTime(parseSetCookie("a=1"), 0), null);
  assert.equal(isExpired(parseSetCookie("a=1"), Date.now()), false);
});

test("isExpired: respects Max-Age=0 and past Expires", () => {
  const now = Date.UTC(2026, 0, 1);
  assert.equal(isExpired(parseSetCookie("a=1; Max-Age=0"), now), true);
  assert.equal(isExpired(parseSetCookie("a=1; Max-Age=1"), now), false);
  assert.equal(isExpired(parseSetCookie("a=1; Expires=Thu, 01 Jan 1970 00:00:00 GMT"), now), true);
});

test("domainMatch: exact host, subdomains and leading dot", () => {
  assert.equal(domainMatch("example.com", "example.com"), true);
  assert.equal(domainMatch("api.example.com", "example.com"), true);
  assert.equal(domainMatch("api.example.com", ".example.com"), true);
  assert.equal(domainMatch("deep.api.example.com", "example.com"), true);
  assert.equal(domainMatch("EXAMPLE.COM", "example.com"), true);
});

test("domainMatch: rejects lookalikes and unrelated hosts", () => {
  assert.equal(domainMatch("notexample.com", "example.com"), false);
  assert.equal(domainMatch("example.com.evil.org", "example.com"), false);
  assert.equal(domainMatch("example.org", "example.com"), false);
  assert.equal(domainMatch("", "example.com"), false);
});

test("domainMatch: IP addresses only match themselves", () => {
  assert.equal(domainMatch("192.168.1.10", "192.168.1.10"), true);
  assert.equal(domainMatch("1.2.3.4", "2.3.4"), false);
  assert.equal(domainMatch("[::1]", "::1"), false);
  assert.equal(domainMatch("::1", "::1"), true);
});

test("pathMatch: RFC 6265 examples", () => {
  assert.equal(pathMatch("/docs", "/docs"), true);
  assert.equal(pathMatch("/docs/", "/docs"), true);
  assert.equal(pathMatch("/docs/web", "/docs"), true);
  assert.equal(pathMatch("/docs", "/docs/"), false);
  assert.equal(pathMatch("/docs/web", "/docs/"), true);
  assert.equal(pathMatch("/doc", "/docs"), false);
  assert.equal(pathMatch("/docsx", "/docs"), false);
  assert.equal(pathMatch("/", "/docs"), false);
  assert.equal(pathMatch("/anything", "/"), true);
});

test("selectCookies: filters by secure, domain, path and expiry", () => {
  const now = Date.UTC(2026, 0, 1);
  const cookies = [
    parseSetCookie("plain=1; Path=/"),
    parseSetCookie("secureOnly=1; Path=/; Secure"),
    parseSetCookie("sub=1; Path=/; Domain=api.example.com"),
    parseSetCookie("other=1; Path=/; Domain=other.com"),
    parseSetCookie("admin=1; Path=/admin"),
    parseSetCookie("old=1; Path=/; Expires=Thu, 01 Jan 1970 00:00:00 GMT"),
  ];
  const chosen = selectCookies(cookies, {
    host: "api.example.com",
    path: "/admin",
    secure: false,
    now,
  });
  assert.deepEqual(chosen.map((c) => c.name), ["admin", "plain", "sub"]);
});

test("selectCookies: longer paths come first and ties keep their order", () => {
  const cookies = [
    parseSetCookie("root=1; Path=/"),
    parseSetCookie("app=1; Path=/app"),
    parseSetCookie("deep=1; Path=/app/settings"),
    parseSetCookie("app2=1; Path=/app"),
  ];
  const chosen = selectCookies(cookies, { host: "example.com", path: "/app/settings/profile" });
  assert.deepEqual(chosen.map((c) => c.name), ["deep", "app", "app2", "root"]);
});

test("selectCookies: secure cookies are sent over HTTPS", () => {
  const cookies = [parseSetCookie("a=1; Secure"), parseSetCookie("b=2")];
  const chosen = selectCookies(cookies, { host: "example.com", path: "/", secure: true });
  assert.deepEqual(chosen.map((c) => c.name), ["a", "b"]);
});

test("buildCookieHeader: joins name=value pairs with encoded values", () => {
  const header = buildCookieHeader([
    { name: "session", value: "abc 123" },
    { name: "theme", value: "dark" },
  ]);
  assert.equal(header, "session=abc%20123; theme=dark");
  assert.equal(buildCookieHeader([]), "");
});

test("parseCookieHeader and buildCookieHeader round-trip", () => {
  const original = { "session id": "x" }; // invalid name is dropped by the parser
  const cookies = parseCookieHeader("session=abc%20123; theme=dark");
  const header = buildCookieHeader(
    Object.entries(cookies).map(([name, value]) => ({ name, value })),
  );
  assert.equal(header, "session=abc%20123; theme=dark");
  assert.deepEqual(parseCookieHeader(header), cookies);
  assert.notDeepEqual(parseCookieHeader("session=abc%20123; theme=dark"), original);
});
