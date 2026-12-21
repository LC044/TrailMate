"""First-frame Web Audio probe. Run as a child of the voice benchmark."""
import sys
from playwright.sync_api import sync_playwright


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        headless=True, args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"]
    )
    page = browser.new_page()
    page.on("console", lambda msg: print(msg.text, file=sys.stderr))
    page.on("pageerror", lambda err: print(err, file=sys.stderr))
    page.goto(sys.argv[1].replace("ws://", "http://"))
    page.evaluate(
        """async url => {
        const ctx = new AudioContext()
        await ctx.resume()
        const ws = new WebSocket(url)
        ws.binaryType = 'arraybuffer'
        ws.onmessage = async ({data}) => {
            const start = performance.now()
            const buffer = await ctx.decodeAudioData(data)
            const decoded = performance.now()
            const src = ctx.createBufferSource()
            src.buffer = buffer
            const meter = ctx.createAnalyser()
            src.connect(meter).connect(ctx.destination)
            src.start()
            const signal = new Float32Array(meter.fftSize)
            const timer = setInterval(() => {
                meter.getFloatTimeDomainData(signal)
                const heard = signal.some(v => Math.abs(v)>0.0001)
                if (heard || performance.now()-start > 1500) {
                    clearInterval(timer)
                    ws.send(JSON.stringify({heard,decode_ms: decoded-start,signal_ms: performance.now()-start}))
                    src.stop()
                    meter.disconnect()
                }
            }, 4)
        }
        ws.onclose = () => window.finished = true
    }""",
        sys.argv[1],
    )
    page.wait_for_function("window.finished", timeout=0)
    browser.close()
