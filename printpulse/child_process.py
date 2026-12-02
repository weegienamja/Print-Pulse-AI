"""Run a bounded child process on both selector and proactor event loops."""

import asyncio
import subprocess


async def run(args, timeout, *, cwd=None, capture=False):
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    finished = asyncio.create_task(asyncio.to_thread(proc.communicate))
    try:
        output, _ = await asyncio.wait_for(asyncio.shield(finished), timeout)
    finally:
        if proc.poll() is None:
            proc.kill()
        await finished
    if proc.returncode:
        raise ValueError("External program exited unsuccessfully")
    return output
