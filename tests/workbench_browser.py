"""可选浏览器验收。使用 Playwright 与本机 Edge，测试进程独占随机端口。"""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]


def verify(page, url, tmp):
    """从真实模式入口进入仿真，验证执行、刷新、回放只读和故障定位。"""
    errors, requests = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: requests.append(request.url) if request.method == "POST" else None)
    page.set_default_timeout(5000)
    page.goto(url)
    page.locator('a[href="/sim"]').click()

    def click(name):
        page.locator("#" + name).click()

    def cursor(value):
        expect(page.locator("#progress")).to_contain_text(f"已执行 {value} /")

    def choose(index):
        page.locator("#preset").select_option(index=index)
        click("create")
        cursor(0)

    click("create")
    cursor(0)
    click("break")
    cursor(4)
    expect(page.locator("#board .token")).to_have_count(0)
    click("step")
    cursor(5)
    expect(page.locator("#board .token")).to_have_text("A")
    page.locator("#time").fill("2")
    click("until")
    cursor(7)
    expect(page.locator("#details")).to_contain_text("DROPPED")
    click("clients")
    expect(page.locator("#board")).to_contain_text("等待中")
    page.reload()
    cursor(7)
    click("finish")
    cursor(33)
    expect(page.locator("#verdict")).to_contain_text("PASS")
    with page.expect_download() as download:
        click("export")
    file = tmp / "sim.json"
    download.value.save_as(file)
    before = len(requests)
    click("back")
    click("replay")
    expect(page.locator("#cursor")).to_contain_text("#33 /")
    page.locator("#slider").focus()
    page.keyboard.press("Home")
    expect(page.locator("#cursor")).to_have_text("#1 / 33")
    assert len(requests) == before
    bad = tmp / "incompatible.json"
    bad.write_text(json.dumps(dict(json.loads(file.read_bytes()), schema="unsupported")))
    page.locator("#file").set_input_files(bad)
    expect(page.locator("#message")).to_contain_text("版本不兼容")
    assert len(requests) == before
    page.locator("#file").set_input_files(file)
    expect(page.locator("#verdict")).to_contain_text("重执行一致")

    for first, owner in [(1, "W1"), (2, "W2")]:
        choose(2)
        click("route")
        cursor(7)
        page.locator(f'[data-first="{first}"]').click()
        cursor(8)
        click("finish")
        cursor(22)
        expect(page.locator("#board")).to_contain_text(owner)

    choose(5)
    click("finish")
    cursor(63)
    page.locator('#timeline [data-jump="22"]').click()
    expect(page.locator("#details")).to_contain_text("INVALIDATED")
    expect(page.locator("#board .token")).to_have_count(2)
    click("latest")
    choose(7)
    click("finish")
    expect(page.locator("#verdict")).to_contain_text("FAIL")
    expect(page.locator("#verdict")).to_contain_text("DUPLICATE")
    expect(page.locator("#cursor")).to_have_text("#15 / 33")
    click("edit")
    page.get_by_label("预期响应（可选）").nth(1).fill("DUPLICATE")
    page.get_by_text("保存草稿", exact=True).click()
    click("create")
    cursor(0)
    click("finish")
    expect(page.locator("#verdict")).to_contain_text("PASS")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert not errors, errors


def main():
    """测试结束后回收本脚本创建的服务与临时下载文件。"""
    with TemporaryDirectory() as folder, sync_playwright() as playwright:
        server = subprocess.Popen([sys.executable, "-B", ROOT / "src/ui/server.py", "--port", "0",
                                   "--artifacts", folder], stdout=subprocess.PIPE, text=True)
        try:
            url = server.stdout.readline().strip().split()[-1]
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            verify(browser.new_page(viewport={"width": 1440, "height": 950}), url, Path(folder))
            browser.close()
            print("PASS: workbench browser")
        finally:
            server.terminate()
            server.wait()


if __name__ == "__main__":
    main()
