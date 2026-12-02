"""Runnable demo for env_schema: typed config, aggregated errors, .env files.

    python example.py
"""

from env_schema import EnvError, EnvSchema, EnvValidationError, Field, load_dotenv_text

SCHEMA = EnvSchema(
    Field.int("PORT", default=8000, minimum=1, maximum=65535),
    Field.str("DATABASE_URL", required=True),
    Field.bool("DEBUG", default=False),
    Field.enum("LOG_LEVEL", ("debug", "info", "warning", "error"), default="info"),
    Field.list("ALLOWED_HOSTS", default=["localhost"]),
    Field.json("FEATURE_FLAGS", default={}),
    Field.secret("API_KEY", required=True),
    prefix="APP_",
)

GOOD = """
# local development
export APP_PORT=9000
APP_DATABASE_URL=postgres://localhost/app
APP_DEBUG=yes
APP_LOG_LEVEL=WARNING
APP_ALLOWED_HOSTS=localhost, 127.0.0.1
APP_FEATURE_FLAGS={"beta": true}
APP_API_KEY=sk_live_donotprintme
"""

BAD = """
APP_PORT=eighty
APP_DATABASE_URL=postgres://localhost/app
APP_LOG_LEVEL=verbose
APP_API_KEY=sk_live_donotprintme
"""


def section(title):
    print(title)
    print("-" * len(title))


def main():
    section("1. A valid .env file")
    raw = load_dotenv_text(GOOD)
    print(f"parsed {len(raw)} variables from the .env text")
    env = SCHEMA.load(raw)
    for name, value in env.masked().items():
        print(f"  {name:<16} {value!r}")

    section("2. Types are real Python values")
    print(f"  PORT + 1        -> {env['PORT'] + 1}")
    print(f"  DEBUG or False  -> {env['DEBUG'] or False}")
    print(f"  len(ALLOWED)    -> {len(env['ALLOWED_HOSTS'])}")
    print(f"  flags['beta']   -> {env['FEATURE_FLAGS']['beta']}")
    print(f"  repr(env)       -> {env!r}")

    section("3. Every problem is reported at once")
    try:
        SCHEMA.load(load_dotenv_text(BAD))
    except EnvValidationError as exc:
        print(exc)
        print(f"  failed keys: {exc.keys()}")

    section("4. Defaults fill the gaps")
    minimal = SCHEMA.load({"APP_DATABASE_URL": "sqlite://local", "APP_API_KEY": "k"})
    print(f"  PORT       = {minimal['PORT']}")
    print(f"  LOG_LEVEL  = {minimal['LOG_LEVEL']!r}")
    print(f"  HOSTS      = {minimal['ALLOWED_HOSTS']}")

    section("5. Definition mistakes fail early")
    for label, build in [
        ("unknown kind", lambda: Field("A", "integer")),
        ("required + default", lambda: Field.str("A", required=True, default="x")),
        ("bad range", lambda: Field.int("A", minimum=10, maximum=1)),
    ]:
        try:
            build()
        except EnvError as exc:
            print(f"  {label:<20} -> {exc}")


if __name__ == "__main__":
    main()
