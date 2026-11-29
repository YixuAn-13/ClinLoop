"""Bind the official local read server to the private Compose network."""

from apps.api.app.db import build_engine
from apps.mcp_server.mcp_server.server import build_mcp_server


def main() -> None:
    engine = build_engine()
    try:
        build_mcp_server(engine).run(
            "streamable-http",
            host="0.0.0.0",
            port=8001,
            json_response=True,
            stateless_http=True,
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
