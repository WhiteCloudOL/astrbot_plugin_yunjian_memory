"""Exercise the compiled view in Chromium, using the actual SDK and extension handlers."""

import secrets
from urllib.parse import urlsplit

from playwright.async_api import Route, async_playwright, expect

# Emulate the small parent postMessage relay only. All HTML, scripts, responses
# and persistence come from the host plugin page service and real backend.
_PARENT = """<!doctype html><html lang="zh-CN"><body style="margin:0">
<script>
window.addEventListener("message", async event => {
    const frame = document.querySelector("iframe");
    if (event.source !== frame.contentWindow || event.origin !== "null") return;
    const {kind,channel,action,requestId,endpoint,body} = event.data;
    if (channel !== 'astrbot-plugin-page') return;
    const reply = fields => event.source.postMessage({...fields,channel}, '*');
    if (kind === "ready") {
        return reply({kind:'context',context:{isDark:false,target:'plugin_page',locale:'zh-CN'}});
    }
    if (kind !== 'request' || action !== 'api:post') return;
    try {
        const data = await window.backend(endpoint,body);
        reply({kind:'response',requestId,ok:true,data:data?.data ?? data});
    } catch(error) {
        reply({kind:'response',requestId,ok:false,error:{message:error.message}});
    }
});
</script>
<iframe title="dashboard" src="/dashboard/index.html"
    sandbox="allow-scripts allow-forms allow-downloads"
    style="border:none;display:block;height:100vh;width:100vw"></iframe></body></html>"""


async def run_browser(manager, post) -> None:
    """Create, read, edit, search and delete actual persistent records in a sandbox."""
    from astrbot.dashboard.services.plugin_page_service import PluginPageService

    pages = PluginPageService(manager)
    plugin = "astrbot_plugin_yunjian_memory"
    args = dict(plugin_name=plugin, view_name="dashboard", username="test")
    secret = secrets.token_hex(32)
    token = pages.issue_plugin_page_asset_token(
        **args, jwt_secret=secret, locale="zh-CN"
    )
    assert token
    session = dict(asset_token=token, locale="zh-CN", theme="light", jwt_secret=secret)
    errors = []
    called = []

    async def relay(endpoint, body):
        try:
            result = await post(endpoint, body)
            called.append(endpoint)
            return result
        except Exception as exc:
            errors.append((endpoint, str(exc)))
            raise

    async def handle(route: Route) -> None:
        parsed = urlsplit(route.request.url)
        path = parsed.path
        if parsed.hostname != "yunjian.test":
            errors.append(("unexpected remote request", parsed.hostname))
            return await route.abort()
        if path == "/":
            return await route.fulfill(
                content_type="text/html; charset=utf-8", body=_PARENT
            )
        if path == "/favicon.ico":
            return await route.fulfill(status=204)
        if path == "/api/plugin/page/bridge-sdk.js":
            payload = await pages.serve_bridge_sdk(**session)
        elif path.startswith("/dashboard/"):
            payload = await pages.serve_page_content(
                **args, **session, asset_path=path.removeprefix("/dashboard/")
            )
        else:
            errors.append(("unknown path", path))
            return await route.abort()
        return await route.fulfill(
            headers=pages.build_security_headers(),
            content_type=payload.content_type,
            body=payload.content,
        )

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        try:
            page = await browser.new_page(
                viewport={"width": 1440, "height": 900}, locale="zh-CN"
            )
            page.set_default_timeout(6500)
            page.on("pageerror", lambda e: errors.append(("script", str(e))))
            await page.expose_function("backend", relay)
            await page.route("**/*", handle)
            await page.goto("https://yunjian.test/")
            frame = page.frame_locator("iframe")

            def button(name):
                return frame.get_by_role("button", name=name, exact=True)

            await button("新建记忆").click()
            note = "我正在制作星港木船模型。"
            field = frame.get_by_label("记忆正文")
            await field.fill(note)
            await frame.get_by_role("combobox", name="从近期会话选择").click()
            await frame.locator(
                '[role="listbox"] [role="option"][data-value="0"]'
            ).click()
            await button("保存记忆").click()
            drawer = frame.get_by_role("dialog", name="记忆详情")
            await expect(drawer.get_by_text(note, exact=True).first).to_be_visible()
            assert (await post("memories", {"q": "星港"}))["total"] == 1
            await button("编辑").click()
            edited = "我的星港木船模型已经完工。"
            await field.fill(edited)
            await button("保存记忆").click()
            await expect(drawer.get_by_text(edited, exact=True).first).to_be_visible()
            await button("关闭").click()
            await button("召回实验室").click()
            await frame.get_by_label("模拟消息").fill("我喜欢喝什么？")
            await button("运行实验").click()
            await expect(frame.locator("pre")).to_contain_text("奶茶")
            for name, title, loaded in (
                ("人物", "人物与关系", ".profiles"),
                ("图谱", "记忆图谱", ".node"),
                ("生命周期", "遗忘与生命周期", ".forecast"),
                ("用量", "用量与性能", ".model-panel"),
                ("设置", "设置与维护", ".config"),
                ("记忆管理", "记忆管理", ".entries"),
            ):
                await button(name).click()
                await expect(frame.locator("h1")).to_have_text(title)
                await expect(frame.locator(loaded).first).to_be_visible()
                await expect(frame.locator('[role="alert"]')).to_have_count(0)
                if name == "设置":
                    before = await post("settings")
                    default = before["schema"]["prompt_inject"]["default"]
                    saved = before["values"]["prompt_inject"]
                    assert saved != default
                    await button("记忆提示词").click()
                    note_field = frame.locator(
                        '[data-setting="prompt_inject"] textarea'
                    )
                    reset = button("将对话引用重置为默认值")
                    await expect(note_field).to_have_value(saved)
                    await reset.click()
                    await expect(note_field).to_have_value(default)
                    await button("撤销对话引用的修改").click()
                    await expect(note_field).to_have_value(saved)
                    await reset.click()
                    await button("预览对话引用提示词").click()
                    await expect(frame.locator("dialog pre")).to_contain_text(default)
                    await button("返回编辑").click()
                    assert (await post("settings"))["values"] == before["values"]
                    await button("检查并保存").click()
                    await expect(frame.locator("dialog .diff")).to_have_count(1)
                    await button("确认保存").click()
                    await expect(frame.locator("dialog")).to_have_count(0)
                    await expect(reset).to_have_count(0)
                    assert (await post("settings"))["values"] == {
                        **before["values"],
                        "prompt_inject": default,
                    }
                    print(
                        "Native prompt preview, per-field reset, undo and isolated save: OK"
                    )
            await frame.get_by_label("搜索记忆").fill("星港")
            await button("搜索").click()
            await expect(frame.locator(".entries")).not_to_contain_text("奶茶")
            await frame.get_by_text(edited, exact=True).first.click()
            await drawer.get_by_role("button", name="彻底删除").click()
            await (
                frame.get_by_role("dialog", name="彻底删除这条记忆？")
                .get_by_role("button", name="彻底删除")
                .click()
            )
            await expect(drawer).to_have_count(0)
            assert (await post("memories", {"q": "星港"}))["total"] == 0
            assert {"overview", "lab", "save", "batch", "memories", "detail"}.issubset(
                called
            )
            assert not errors, errors
            print(
                "Browser",
                browser.version,
                "native SDK, sandbox, SQLite CRUD, lab and eight pages: OK",
            )
        except Exception:
            print("Browser diagnostic", called, errors)
            print((await frame.locator("body").inner_text())[-500:])
            raise
        finally:
            await browser.close()
