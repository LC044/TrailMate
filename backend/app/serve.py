"""Serve both HUD listeners under one application lifecycle."""
import argparse
import asyncio

import uvicorn
from fastapi import FastAPI


async def serve(app: FastAPI, port: int, https_port: int | None = None,
                cert: str | None = None, key: str | None = None) -> None:
    def listener(port: int, **ssl) -> uvicorn.Server:
        return uvicorn.Server(uvicorn.Config(
            app, host="0.0.0.0", port=port, lifespan="off", proxy_headers=False,
            timeout_graceful_shutdown=10, **ssl,
        ))

    servers = [listener(port)]
    if https_port:
        servers.append(listener(https_port, ssl_certfile=cert, ssl_keyfile=key))

    def stop() -> None:
        for server in servers:
            server.should_exit = True

    async def run(server: uvicorn.Server) -> None:
        try:
            await server.serve()
        finally:
            stop()

    async with app.router.lifespan_context(app):
        async with asyncio.TaskGroup() as group:
            for server in servers:
                group.create_task(run(server))


if __name__ == "__main__":
    from .main import app

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--https-port", type=int)
    parser.add_argument("--cert")
    parser.add_argument("--key")
    try:
        asyncio.run(serve(app, **vars(parser.parse_args())))
    except KeyboardInterrupt:
        pass
