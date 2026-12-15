"""Re-draw the README diagrams: edit diagrams.html, then run  python docs/diagrams/render.py
Needs:  python -m pip install playwright  and  python -m playwright install chromium"""
import asyncio
from pathlib import Path

from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "images"
FIGURES = ["workflow", "architecture", "deadzone", "packets", "wiring"]


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1300, "height": 900}, device_scale_factor=2)
        await page.goto((HERE / "diagrams.html").as_uri())
        await page.wait_for_timeout(800)
        for name in FIGURES:
            await page.locator("#" + name).screenshot(path=str(OUT / f"{name}.png"), omit_background=True)
        await browser.close()


asyncio.run(main())
