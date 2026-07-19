import time
import math
import asyncio
import json
import traceback
from typing import Callable, Optional, Literal

from hyperot.events import MessageEvent
from hyperot import hyperogger, configurator

from . import AgentCoreBase

config = configurator.BotConfig.get("hyper-bot")
logger = hyperogger.Logger()
logger.set_level(config.log_level)


class MessageCollector:
    def __init__(self, sid: int, stype: Literal["grp", "usr"], core: AgentCoreBase):
        self.collected = []
        self.sid = sid
        self.stype = stype
        self.delay = 8
        self.core = core
        self.doing_task: Optional[asyncio.Task] = None
        self.last_receive: float = 0
        self.active = False
        self.replying = False
        self.checking = False
        self.checked = 0

    async def _sleep(self, callback: Callable) -> None:
        try:
            while True:
                await asyncio.sleep(self.delay)
                if self.checked < 3:
                    self.checking = True
                    self.checked += 1
                    logger.debug(f"{self.stype} {self.sid} : 准备检查")
                    rs = await self.core.checker(str(self.collected))
                    if not rs:
                        logger.debug(f"{self.stype} {self.sid} : 检查未通过，继续收集")
                        self.checking = False
                        continue
                else:
                    logger.debug(f"{self.stype} {self.sid} : 检查次数到达三次，跳过检查")
                self.replying = True
                logger.debug(f"{self.stype} {self.sid} : 完成收集，共{len(self.collected)}事件")
                try:
                    await callback(str(self.collected), self.sid, self.stype)
                except Exception as e:
                    logger.error(str(e))
                    logger.error(traceback.format_exc())
                self.active = False
                break
        except asyncio.CancelledError:
            pass

    async def update_sleep(self, last: float, length: int) -> None:
        rate = last / self.delay
        weight_length = 1 if length * 0.2 <= 1 else length * 0.2
        self.delay = (2 / 3) * (1 - math.cos(math.pi * rate)) + (2 / 3) * weight_length + 2.5
        if self.delay >= 16:
            self.delay = 16
        if self.delay <= 5:
            self.delay = 5
        logger.debug(f"{self.stype} {self.sid} : 调整延时为 {self.delay} s，比率 {rate}")

    async def collect(self, event: MessageEvent, callback: Callable) -> None:
        while self.checking:
            await asyncio.sleep(0.01)
        if not self.active or self.replying:
            return
        self.collected.append(json.dumps(event.data))
        logger.debug(f"{self.stype} {self.sid} : 收集 {event.data}")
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
            self.delay = max(min(self.delay * weight_length, 16), 5)
        self.last_receive = time.time()
