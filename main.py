import traceback
import asyncio
import math
import time
from typing import Optional, Callable, cast
import agconfig
import hyperot

hyperot.init()

from hyperot import listener, Client
from hyperot.events import *
from hyperot.segments import *

from core.openai_compatible import CoreOpenAI

CONFIG = agconfig.BotConfig

config: CONFIG = configurator.BotConfig.get("hyper-bot")
logger = hyperogger.Logger()
logger.set_level(config.log_level)

NON_MSG_EVENT = Union[
    NoticeEvent,
    RequestEvent
]


class HyperAgent:
    def __init__(self):
        self.ag: CoreOpenAI = cast(CoreOpenAI, cast(object, None))
        self.acted = 0
        self.heartbeat_task: asyncio.Task = cast(asyncio.Task, cast(object, None))
        self.collectors: dict[str, MessageCollector] = {}

    async def heartbeat(self):
        base_time = 5

        while True:
            last_acted = self.acted
            await asyncio.sleep(60 * base_time)
            if base_time >= 2:
                await self.ag.event_handler(
                    event=f"Heartbeat {base_time} mins",
                    ev_type="system",
                    scene_id=0
                )
            delta = self.acted - last_acted
            if delta == 0:
                base_time = base_time * 4
            elif 0 < delta / base_time <= 0.7:
                base_time = base_time * 2
            elif 0.7 < delta / base_time <= 1:
                base_time = base_time * 1
            elif 1 < delta / base_time <= 1.2:
                base_time = base_time * 0.5
            elif 1.2 < delta / base_time <= 2:
                base_time = base_time * 0.25
            else:
                base_time = base_time * 0.12

            if base_time < 2:
                base_time = 2

    async def serve(self, actions: listener.Actions):
        if self.ag is None:
            assert isinstance(config.others, agconfig.AutoOther)
            self.ag = CoreOpenAI(
                bot_api=actions,
                key=str(config.others.openai_key),
                model=str(config.others.openai_model),
                base_url=str(config.others.openai_endpoint),
            )

        if self.heartbeat_task is None:
            self.heartbeat_task = asyncio.create_task(self.heartbeat())

    async def general_handler(self, event: NON_MSG_EVENT, actions: listener.Actions):
        assert isinstance(config.others, agconfig.AutoOther)
        if hasattr(event, "group_id") and int(event.group_id) not in config.others.white:
            return

        await self.serve(actions)

        await self.ag.event_handler(
            event=event,
            ev_type="nonmsg",
            scene_id=0
        )
        self.acted += 1

    async def grp_cb(self, ev: str, scene_id: int) -> None:
        await self.ag.event_handler(
            event=ev,
            ev_type="group",
            scene_id=scene_id
        )
        self.acted += 1

    async def message_handler(self, event: MessageEvent, actions: listener.Actions) -> None:
        assert isinstance(config.others, agconfig.AutoOther)
        if isinstance(event, GroupMessageEvent) and int(event.group_id) not in config.others.white:
            return

        await self.serve(actions)

        if isinstance(event, GroupMessageEvent):
            while str(event.group_id) in self.collectors.keys() and self.collectors[str(event.group_id)].replying:
                await asyncio.sleep(0.01)

            if str(event.group_id) not in self.collectors.keys():
                self.collectors[str(event.group_id)] = MessageCollector(event.group_id)
                self.collectors[str(event.group_id)].active = True
            await self.collectors[str(event.group_id)].collect(event, self.grp_cb)
            try:
                while self.collectors[str(event.group_id)].active:
                    await asyncio.sleep(0.01)
                del self.collectors[str(event.group_id)]
            except KeyError:
                pass

            return

        await self.ag.event_handler(  # private
            event=event,
            ev_type="private",
            scene_id=event.user_id
        )
        self.acted += 1


class MessageCollector:
    def __init__(self, gid: int):
        self.collected = []
        self.gid = gid
        self.delay = 7
        self.doing_task: Optional[asyncio.Task] = None
        self.last_receive: float = 0
        self.active = False
        self.replying = False

    async def _sleep(self, callback: Callable) -> None:
        try:
            await asyncio.sleep(self.delay)
            self.replying = True
            logger.debug(f"{self.gid} : 完成收集，共{len(self.collected)}事件")
            try:
                await callback(str(self.collected), self.gid)
            except Exception as e:
                logger.error(str(e))
                logger.error(traceback.format_exc())
            self.active = False
            del self
        except asyncio.CancelledError:
            pass

    async def update_sleep(self, last: float, length: int) -> None:
        rate = last / self.delay
        weight_length = 1 if length * 0.2 <= 1 else length * 0.2
        self.delay = (2 / 3) * (1 - math.cos(math.pi * rate)) + (2 / 3) * weight_length + 1
        if self.delay >= 12:
            self.delay = 12
        if self.delay <= 3:
            self.delay = 3
        logger.debug(f"{self.gid} : 调整延时为 {self.delay} s，比率 {rate}")

    async def collect(self, event: MessageEvent, callback: Callable) -> None:
        if not self.active or self.replying:
            return
        self.collected.append(json.dumps(event.data))
        logger.debug(f"{self.gid} : 收集 {event.data}")
        if isinstance(self.doing_task, asyncio.Task) and self.doing_task.done():
            self.doing_task = None
        if isinstance(self.doing_task, asyncio.Task):
            self.doing_task.cancel()
        self.doing_task = asyncio.create_task(self._sleep(callback))
        if len(self.collected) > 1:
            await self.update_sleep(time.time() - self.last_receive, len(str(event.message)))
        else:
            length = len(str(event.message))
            weight_length = 1 if length * 0.2 <= 1 else length * 0.2
            self.delay = max(min(self.delay * weight_length, 12), 3)
        self.last_receive = time.time()


with Client() as cli:
    hyperagent = HyperAgent()
    cli.subscribe(hyperagent.message_handler, GroupMessageEvent)
    cli.subscribe(hyperagent.message_handler, PrivateMessageEvent)
    cli.subscribe(hyperagent.general_handler, GroupMemberIncreaseEvent)
    cli.subscribe(hyperagent.general_handler, GroupRecallEvent)
    cli.subscribe(hyperagent.general_handler, GroupMuteEvent)
    cli.subscribe(hyperagent.general_handler, NotifyEvent)
    cli.subscribe(hyperagent.general_handler, UnrecognizedEvent)  # I do think he can handle this

    asyncio.get_event_loop().run_until_complete(cli.run())
