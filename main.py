# -*- coding: utf-8 -*-
"""舞小战 · 舞战纪查询 —— AstrBot 适配层。

业务全在 ``core/`` 里，这一层只做三件事：取会话标识、渲染回复、管权限。
"""

from __future__ import annotations

from pathlib import Path

from astrbot.api import AstrBotConfig, logger, star
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.core.platform.message_type import MessageType
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

from .core import ApiError, AuthError, LoginManager, Service, Store, WdClient

PLUGIN_NAME = "astrbot_plugin_dancebattle"
VERSION = "0.1.0"


class DanceBattle(star.Star):
    def __init__(self, context: star.Context, config: AstrBotConfig) -> None:
        super().__init__(context, config)
        self.config = config
        self.data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
        self.data_dir.mkdir(parents=True, exist_ok=True)

        base = str(config.get("api_base") or "https://message.shenghuayule.com")
        timeout = int(config.get("request_timeout") or 20)
        self.client = WdClient(base, timeout=timeout)
        self.store = Store(self.data_dir)
        self.login = LoginManager(
            self.client, app_version=str(config.get("app_version") or "")
        )
        self.service = Service(
            client=self.client,
            store=self.store,
            login=self.login,
            data_dir=self.data_dir,
            cooldown=int(config.get("cooldown_seconds") or 10),
        )

    async def initialize(self) -> None:
        logger.info(f"[dancebattle] 舞小战 v{VERSION} 已加载，数据目录 {self.data_dir}")

    async def terminate(self) -> None:
        await self.client.close()

    # ------------------------------------------------------------ 工具
    @staticmethod
    def _args(event: AstrMessageEvent) -> list[str]:
        text = (event.get_message_str() or "").strip()
        if not text:
            return []
        parts = text.split()
        return parts[1:]

    @staticmethod
    def _origin(event: AstrMessageEvent) -> str:
        origin = getattr(event, "unified_msg_origin", "") or ""
        if origin:
            return origin
        try:
            platform = event.get_platform_name()
        except Exception:  # noqa: BLE001
            platform = "unknown"
        gid = event.get_group_id() or ""
        sid = event.get_sender_id() or ""
        return f"{platform}:{gid or 'private'}:{sid}"

    @staticmethod
    def _sender(event: AstrMessageEvent) -> str:
        """登录流程按发送者绑定，群里发起、私聊补验证码才能接上。"""
        try:
            return str(event.get_sender_id() or "")
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _mask_phone(phone: str) -> str:
        """日志里已经出现过号码了，回显就别再打一遍。"""
        p = str(phone or "")
        if len(p) >= 7:
            return p[:3] + "****" + p[-4:]
        return "***"

    @staticmethod
    def _is_group(event: AstrMessageEvent) -> bool:
        try:
            if event.get_message_type() == MessageType.GROUP_MESSAGE:
                return True
        except Exception:  # noqa: BLE001
            pass
        return bool(event.get_group_id())

    def _is_owner(self, event: AstrMessageEvent) -> bool:
        owner = str(self.config.get("owner_qq") or "").strip()
        if not owner:
            return True
        return str(event.get_sender_id() or "") == owner

    def _group_allowed(self, event: AstrMessageEvent) -> bool:
        allowed = str(self.config.get("allowed_groups") or "*").strip()
        if allowed in ("", "*"):
            return True
        gid = str(event.get_group_id() or "")
        wanted = {x.strip() for x in allowed.replace("，", ",").split(",") if x.strip()}
        return gid in wanted

    def _deny_reason(self, event: AstrMessageEvent) -> str:
        if self._is_group(event):
            if not self._group_allowed(event):
                return "本群没开这个功能。"
            return ""
        if not bool(self.config.get("allow_private", True)):
            return "私聊没开，去群里用吧。"
        return ""

    # ------------------------------------------------------------ 命令
    @filter.command("战纪登录", alias={"wdclogin", "舞战纪登录"})
    async def cmd_login(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        if bool(self.config.get("login_admin_only", False)) and not self._is_owner(event):
            yield event.plain_result("只有主人能发起登录。")
            return

        args = self._args(event)
        use_captcha = any(a.lower() in ("captcha", "图形码") for a in args)
        # 号码从参数里挑：跳过 captcha 这类开关词
        typed = ""
        for item in args:
            if item.lower() in ("captcha", "图形码"):
                continue
            if item.isdigit():
                typed = item
                break

        origin = self._origin(event)
        sender = self._sender(event)
        in_group = self._is_group(event)
        reused = False

        if typed:
            # 手机号只允许在私聊里输：群里发一次就会永远留在日志里
            if in_group:
                yield event.plain_result(
                    "首次登录请私聊我——手机号和验证码发群里等于把账号送人。\n"
                    "私聊登录过一次之后，群里只发 /战纪登录 就能复用。"
                )
                return
            phone = typed
            source = "typed"
        else:
            phone, source = await self.service.reusable_phone(sender)
            if not phone:
                if in_group:
                    yield event.plain_result(
                        "还没有可复用的登录。\n"
                        "先在私聊里发一次 /战纪登录 <手机号>，之后群里只发 /战纪登录 就行。"
                    )
                else:
                    yield event.plain_result(
                        "用法：/战纪登录 <手机号>\n"
                        "默认直接发短信，你回 /战纪短信码 四位就完事。\n"
                        "登录过一次后，再发 /战纪登录 会复用上次的号码。"
                    )
                return

        try:
            blob = await self.service.begin_login(
                sender, phone, origin, use_captcha=use_captcha
            )
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"发短信失败：{exc}")
            return

        masked = self._mask_phone(phone)
        if source == "self":
            prefix = f"复用你的 {masked}，"
        elif source == "last":
            # 群里的 member_openid 和私聊的 user_openid 不是同一个值，
            # 认不出「你」是谁，只能退到最近一次成功登录的号码，得说清楚。
            prefix = f"复用最近登录的 {masked}，"
        else:
            prefix = f"{masked}，"
        if blob is None:
            if in_group:
                tip = "验证码直接发群里也行（一次性）：/战纪短信码 四位"
                if source == "last":
                    tip += "\n（群消息只带得到群内成员标识，认不出是不是本人；要是错了，私聊重登一次覆盖。）"
                yield event.plain_result(f"{prefix}短信已发出。\n{tip}")
            else:
                yield event.plain_result(f"{prefix}短信已发出，回 /战纪短信码 四位。")
            return
        out = self.data_dir / "tmp" / f"captcha_{abs(hash(origin)) % 10000:04d}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(blob)
        yield event.image_result(str(out))
        yield event.plain_result(f"{prefix}图形码 4 位，发 /战纪验证码 1234 给我。")

    @filter.command("战纪验证码", alias={"wdcv"})
    async def cmd_captcha(self, event: AstrMessageEvent, arg: str = ""):
        args = self._args(event)
        code = args[0] if args else ""
        sender = self._sender(event)
        try:
            await self.service.submit_captcha(sender, code)
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"图形码没过：{exc}")
            return
        yield event.plain_result("图形码通过，短信已发出。收到后发 /战纪短信码 四位。")

    @filter.command("战纪短信码", alias={"wdcs"})
    async def cmd_sms(self, event: AstrMessageEvent, arg: str = ""):
        args = self._args(event)
        code = args[0] if args else ""
        origin = self._origin(event)
        sender = self._sender(event)
        try:
            cred = await self.service.submit_sms(sender, code, origin)
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"登录没成：{exc}")
            return
        name = cred.get("name") or ""
        tail = f"（{name}）" if name else ""
        yield event.plain_result(
            f"登录成功，绑定 ID {cred.get('user_id')}{tail}。\n"
            "手机号已记住：以后只发 /战纪登录 就能复用。\n"
            "试试 /mywd 看个人信息。"
        )

    @filter.command("战纪token", alias={"wdctoken"})
    async def cmd_token(self, event: AstrMessageEvent, arg: str = ""):
        if self._is_group(event):
            yield event.plain_result("token 只走私聊。")
            return
        if not self._is_owner(event):
            yield event.plain_result("这条只有主人能用。")
            return
        args = self._args(event)
        if len(args) < 2:
            yield event.plain_result("用法：/战纪token <userId> <token>")
            return
        origin = self._origin(event)
        try:
            cred = await self.service.put_token(origin, args[0], args[1])
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"存不下：{exc}")
            return
        yield event.plain_result(f"凭证已保存（ID {cred['user_id']}），可以用 /mywd 了。")

    @filter.command("战纪退出", alias={"wdcquit"})
    async def cmd_logout(self, event: AstrMessageEvent, arg: str = ""):
        origin = self._origin(event)
        sender = self._sender(event)
        args = self._args(event)
        forget = any(a in ("清除", "全部", "forget") for a in args)
        result = await self.service.logout(origin, sender=sender, forget_phone=forget)
        if forget:
            yield event.plain_result(
                "凭证和记住的手机号都清掉了，下次要重新发号码。"
            )
            return
        if result["cred"]:
            yield event.plain_result(
                "本会话凭证已清除。\n"
                "手机号还记着，再发 /战纪登录 就能免输号码；"
                "要连号码一起清，发 /战纪退出 清除。"
            )
        else:
            yield event.plain_result("本来就没登录。")

    @filter.command("战纪状态", alias={"wdcstatus"})
    async def cmd_status(self, event: AstrMessageEvent, arg: str = ""):
        origin = self._origin(event)
        sender = self._sender(event)
        st = await self.service.status(origin, sender)
        if not st["logged_in"]:
            pending = st.get("pending_stage") or ""
            tip = ""
            if pending == "captcha":
                tip = "\n正在等图形码：/战纪验证码 四位"
            elif pending == "sms":
                tip = "\n正在等短信码：/战纪短信码 四位"
            extra = ""
            if st.get("remembered"):
                masked = self._mask_phone(st.get("phone") or "")
                if st.get("phone_source") == "self":
                    extra = f"\n已记住你的 {masked}：发 /战纪登录 即可免输号码。"
                else:
                    extra = (
                        f"\n可复用最近登录的 {masked}：发 /战纪登录 即可免输号码。\n"
                        "（群消息只带得到群内成员标识，认不出是不是本人，所以用的是最近一次登录的号。）"
                    )
            yield event.plain_result(f"未登录。{tip}{extra}")
            return
        yield event.plain_result(
            f"已登录\nID：{st['user_id']}\n绑定于：{st['saved_at']}\n"
            f"本机共 {st['total_accounts']} 个账号"
        )

    @filter.command("mywd", alias={"个人信息"})
    async def cmd_mywd(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        origin = self._origin(event)
        try:
            path = await self.service.render_profile(origin)
        except AuthError as exc:
            yield event.plain_result(str(exc))
            return
        except ApiError as exc:
            yield event.plain_result(f"查不动：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[dancebattle] 个人信息图失败：{type(exc).__name__}: {exc}")
            yield event.plain_result(f"画图失败：{type(exc).__name__}")
            return
        yield event.image_result(str(path))

    @filter.command("战纪战绩", alias={"wdcplay"})
    async def cmd_recent(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        origin = self._origin(event)
        try:
            rows = await self.service.fetch_recent(origin)
        except AuthError as exc:
            yield event.plain_result(str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"查不动：{exc}")
            return
        if not rows:
            yield event.plain_result("最近没有游玩记录。")
            return
        lines = ["最近游玩（初级/中级/高级 · 定数）："]
        for r in rows:
            diff = f"{r['level_name'] or '?'} {r['level']}"
            lines.append(
                f"{r['song']} [{diff}] {r['percentage']}% "
                f"P{r['perfect']}/G{r['great']}/M{r['miss']} C{r['max_combo']}"
            )
        yield event.plain_result("\n".join(lines))

    @filter.command("战纪战力", alias={"wdcrt", "战力"})
    async def cmd_rating(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        origin = self._origin(event)
        try:
            path = await self.service.render_rating_image(origin)
        except AuthError as exc:
            yield event.plain_result(str(exc))
            return
        except ApiError as exc:
            yield event.plain_result(f"查不动：{exc}")
            return
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[dancebattle] 战力图失败：{type(exc).__name__}: {exc}")
            yield event.plain_result(f"画图失败：{type(exc).__name__}")
            return
        yield event.image_result(str(path))

    @filter.command("战纪总榜", alias={"wdctop"})
    async def cmd_top(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        args = self._args(event)
        lang = args[0] if args else ""
        origin = self._origin(event)
        try:
            rows = await self.service.fetch_top(origin, lang)
        except AuthError as exc:
            yield event.plain_result(str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"查不动：{exc}")
            return
        if not rows:
            yield event.plain_result("榜单是空的，可能接口变了。")
            return
        lines = [f"全国总榜{(' · ' + lang) if lang else ''}："]
        for r in rows:
            lines.append(f"{r['rank']:>2}. {r['name']}  {r['value']}")
        yield event.plain_result("\n".join(lines))

    @filter.command("战纪曲目", alias={"wdcsong"})
    async def cmd_song(self, event: AstrMessageEvent, arg: str = ""):
        deny = self._deny_reason(event)
        if deny:
            yield event.plain_result(deny)
            return
        args = self._args(event)
        # 最后一个词如果是语言就当成过滤条件
        lang = ""
        if args and args[-1] in {"国语", "粤语", "韩语", "韩文", "欧美",
                                 "其它", "其他", "日语"}:
            lang = args[-1]
            args = args[:-1]
        key = " ".join(args).strip()
        if not key:
            yield event.plain_result(
                "用法：/战纪曲目 <关键词> [语言]\n"
                "语言可选：国语/粤语/韩语/欧美/其它/日语"
            )
            return
        origin = self._origin(event)
        try:
            rows = await self.service.search_song(origin, key, lang=lang)
        except AuthError as exc:
            yield event.plain_result(str(exc))
            return
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"查不动：{exc}")
            return
        if not rows:
            tail = f"（{lang}）" if lang else ""
            yield event.plain_result(f"没搜到「{key}」{tail}。")
            return
        head = f"搜到 {len(rows)} 首" + (f"（{lang}）" if lang else "") + "："
        lines = [head]
        for r in rows:
            bits = [f"[{r['id']}] {r['name']}"]
            if r["singer"]:
                bits.append(f"· {r['singer']}")
            meta = []
            if r["lang"]:
                meta.append(r["lang"])
            if r["bpm"]:
                meta.append(f"{float(r['bpm']):g} BPM")
            if r["play"]:
                meta.append(f"热度 {r['play']}")
            if meta:
                bits.append("  " + " · ".join(meta))
            lines.append("".join(bits))
            if r.get("mine"):
                m = r["mine"]
                acc = m.get("acc")
                acc_text = f"{float(acc):.2f}%" if acc not in (None, "") else "-"
                rank = m.get("rank")
                rank_text = f"  排名 {rank}" if rank not in (None, "") else ""
                lines.append(f"      我：{m.get('diff', '')} {acc_text}{rank_text}")
        yield event.plain_result("\n".join(lines))

    @filter.command("战纪调试", alias={"wdcdbg"})
    async def cmd_debug(self, event: AstrMessageEvent, arg: str = ""):
        if not self._is_owner(event):
            yield event.plain_result("这条只有主人能用。")
            return
        args = self._args(event)
        path = args[0] if args else ""
        if not path.startswith("/"):
            yield event.plain_result("用法：/战纪调试 /user/musicAcademy/info")
            return
        origin = self._origin(event)
        try:
            text = await self.service.debug(origin, path)
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(f"错了：{exc}")
            return
        yield event.plain_result(text)
