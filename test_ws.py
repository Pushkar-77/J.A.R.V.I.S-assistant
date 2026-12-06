import asyncio
import json
import sys

import websockets


async def main():
    async with websockets.connect("ws://127.0.0.1:8000/ws/chat") as ws:
        await ws.send(sys.argv[1])
        while True:
            msg = json.loads(await ws.recv())
            if msg["type"] == "token":
                print(msg["text"], end="", flush=True)
            else:
                print()
                print(msg)
                break


asyncio.run(main())