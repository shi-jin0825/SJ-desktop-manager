# -*- coding: utf-8 -*-
"""配置管理模块：分类、分配关系、倒计时与界面设置持久化到 config.json。

数据安全约定（P0）：
    * 写入：先写 config.json.tmp → fsync → os.replace 原子替换，
      断电/崩溃时不会留下半截文件。
    * 备份：每次成功写入前，把上一份「好配置」留成 config.json.bak。
    * 读取：主文件坏了自动回退 .bak，并把损坏文件留成 .corrupt-<时间戳>
      供人工检查；再坏才回默认配置（且不再静默 —— 由 load_status 告知调用方）。
"""
import json
import os
import sys
import time


def _config_dir() -> str:
    """config.json 所在目录。

    PyInstaller --onefile 会把代码解到 %TEMP%\\_MEIxxxx，__file__ 落在
    那里，退出即被删——打包版必须用 sys.executable 所在目录，否则用户
    每次启动都是全新配置（分类 / 倒计时全丢）。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


CONFIG_FILE = os.path.join(_config_dir(), "config.json")

# 备份 / 临时文件后缀
BAK_SUFFIX = ".bak"
TMP_SUFFIX = ".tmp"

# 归类 key 的版本：1 = 老版按文件名，2 = 按规范化路径
ASSIGN_KEY_VERSION = 2

_MISSING = object()      # _fill 区分「字段缺失」和「字段为 None」的哨兵

DEFAULT_CONFIG = {
    "categories": ["工具", "办公", "娱乐"],
    # key: 桌面项的规范化路径（旧版是文件名） -> value: 分类名
    "assignments": {},
    # 界面设置（如 theme: light / dark）
    # pomodoro_minutes / pomodoro_break：番茄钟专注与休息时长（分钟）
    # pomodoro：进行中的番茄钟（重启后恢复；None = 没有在跑）
    # pomo_stats：{"sessions": 轮数, "focus_minutes": 累计专注分钟}
    "settings": {"theme": "light",
                 "pomodoro_minutes": 45,
                 "pomodoro_break": 5,
                 "pomodoro": None,
                 "pomo_stats": {"sessions": 0, "focus_minutes": 0}},
    # 专属倒计时（倒数日）：[{id, title, date, note, repeat, created}]
    "countdowns": [],
    # 日程计划（时间管理页）：[{id, title, date, note, done, done_at, created}]
    # date 可为空 = 不限日期的待办；done_at 记录勾选完成的日期
    "plans": [],
    # 日程计划是否按用户手动拖拽的顺序展示（拖过一次自动置 True）
    "plans_manual_order": False,
    # 归类 key 方案版本（用于旧配置自动迁移）
    "assign_key_version": ASSIGN_KEY_VERSION,
}


def item_key(path: str) -> str:
    """桌面项在 assignments 里的 key：规范化后的绝对路径。

    早先直接用文件名做 key，于是「文件改名 / 移动后归类静默失效」，
    而且用户桌面与公共桌面的同名项目会互相顶掉。改成路径后这两个问题
    都没了；大小写不敏感用 normcase 统一（Windows 下等价）。
    """
    return os.path.normcase(os.path.abspath(path))


def _read_json(path: str):
    """读一个 JSON 文件；坏了返回 None（不抛）。"""
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, UnicodeDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


class ConfigManager:
    def __init__(self, path: str = CONFIG_FILE):
        self.path = path
        # 加载结果说明："" 正常 / "recovered" 从备份恢复 / "reset" 已重置为默认
        self.load_status = ""
        self.status_note = ""
        self.load_note = ""             # 无事故但值得一提的情况（如从备份找回）
        self._resave_needed = False     # 读取走过兜底路径 → 读完立刻写回主文件
        self.save_error = ""            # 最近一次写盘失败的错误文本（"" = 正常）
        self.error_reporter = None      # App 挂的「写盘失败」通知回调
        self.unresolved_count = 0       # 归类 key 无法对应到当前桌面项的条数
        self.unresolved_note = ""       # 上一条的人类可读说明（供 UI 提示）
        self.data = self._load()
        self._migrate()
        if self._resave_needed:
            # 兜底路径捞出来的配置必须立刻落盘。否则主文件一直是缺的/坏的，
            # 下次启动又会走一遍兜底 —— 用户看到的就是每次启动都来一遍提示。
            self._resave_needed = False
            self.save()

    def _migrate(self):
        """旧配置升级：把 assign_key_version 提到当前版本。"""
        if int(self.data.get("assign_key_version", 1) or 1) >= ASSIGN_KEY_VERSION:
            return
        # 旧的「文件名 key」不动 —— get_category / migrate_assignments
        # 会在扫描到对应文件时自动换成路径 key，用户看不到任何丢失。
        self.data["assign_key_version"] = ASSIGN_KEY_VERSION
        self.save()

    # ---------------- 读取 ----------------
    def _load(self) -> dict:
        existed = os.path.isfile(self.path)
        data = _read_json(self.path)
        if data is not None:
            self.load_status = ""
            return self._fill(data)

        # 主文件读不出来 —— 先试备份
        bak = self.path + BAK_SUFFIX
        recovered = _read_json(bak)
        if recovered is not None:
            self._resave_needed = True
            if existed:
                # 主文件在、但坏了：这才是真的要告知用户的事故
                kept = self._quarantine()
                self.load_status = "recovered"
                self.status_note = (
                    "config.json 读取失败，已从 config.json.bak 恢复；" +
                    ("损坏的原件保留为 %s" % os.path.basename(kept) if kept
                     else "损坏的原件无法改名保留，已被覆盖。"))
            else:
                # 主文件压根不在（手动删过 / 上次隔离后没写回）：没有任何东西
                # 坏，只是把备份里的数据接回来。以前这种情况被当成「损坏已恢复」
                # 报警，于是只要 .bak 在、config.json 不在，每次启动都弹一次，
                # 而且文案里的 corrupt-* 文件名是现编的 —— 那个文件从未产生。
                self.load_status = ""
                self.load_note = "已从 config.json.bak 找回上次的配置"
            return self._fill(recovered)

        if existed:
            kept = self._quarantine()
            self._resave_needed = True
            self.load_status = "reset"
            self.status_note = (
                "config.json 与备份都已损坏，已重置为默认配置；" +
                ("原件保留为 %s" % os.path.basename(kept) if kept
                 else "损坏的原件无法改名保留，已被覆盖。"))
        else:
            self.load_status = ""      # 第一次用，本来就没有文件
        return self._fill({})

    def _fill(self, data: dict) -> dict:
        """补全缺失字段 + 校验类型，避免旧配置升级后 KeyError / AttributeError。

        「合法 JSON、错误结构」的配置（比如 settings 被写成 null、
        categories 写成字符串）以前会穿透到 get_setting() 抛
        AttributeError，App.__init__ 直接死，pythonw 下表现为双击没反应。
        类型不匹配的字段直接回退默认值——损失个别设置，好过打不开软件。
        """
        if not isinstance(data, dict):
            data = {}
        for key, val in DEFAULT_CONFIG.items():
            default = json.loads(json.dumps(val))
            cur = data.get(key, _MISSING)
            if cur is _MISSING or not isinstance(cur, type(val)):
                data[key] = default
            elif isinstance(val, dict):
                # dict 字段逐键兜底：settings 缺 theme 之类时不至于 KeyError
                for sub_key, sub_val in val.items():
                    cur.setdefault(sub_key, json.loads(json.dumps(sub_val)))
        return data

    def _corrupt_name(self) -> str:
        return "%s.corrupt-%s" % (self.path, time.strftime("%Y%m%d-%H%M%S"))

    def _quarantine(self) -> str:
        """把读不出来的原件挪到一边，留给用户人工检查。

        返回实际保留的文件路径；没保住返回 ""（调用方据此决定文案能不能提
        这个文件 —— 以前文案无条件说"已保留为 xxx"，文件其实没生成）。
        """
        dest = self._corrupt_name()
        n = 1
        while os.path.exists(dest):      # 同一秒内连续两次隔离，别互相覆盖
            dest = "%s-%d" % (self._corrupt_name(), n)
            n += 1
        try:
            os.replace(self.path, dest)
            return dest
        except OSError:
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass
        return ""

    # ---------------- 写入 ----------------
    # 写盘彻底失败（盘满 / 目录只读，比如 exe 被装进 Program Files）时不向上
    # 抛 OSError——所有 set_setting / 归类操作都在 Tk 回调里，抛出去只会被
    # Tk 吞掉、操作看着成功了其实没落盘。改为记录 save_error 并通知
    # error_reporter（App 挂一个弹窗上来），本次修改留在内存里、下次启动
    # 回退到磁盘上的旧值，用户至少知道发生了什么。
    def save(self):
        """原子写入：临时文件 → fsync → os.replace，并保留上一份为 .bak。"""
        try:
            self._save_atomic()
            self.save_error = ""
        except OSError as e:
            self.save_error = str(e)
            reporter = getattr(self, "error_reporter", None)
            if reporter is not None:
                try:
                    reporter(str(e))
                except Exception:
                    pass

    def _save_atomic(self):
        text = json.dumps(self.data, ensure_ascii=False, indent=2)
        tmp = self.path + TMP_SUFFIX
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            # 临时文件都写不出去（盘满 / 只读）：退回直接写，至少不留半截 tmp
            try:
                if os.path.isfile(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)
            return

        # 备份上一份「好配置」
        try:
            if os.path.isfile(self.path):
                with open(self.path, "rb") as src, \
                        open(self.path + BAK_SUFFIX, "wb") as dst:
                    dst.write(src.read())
        except OSError:
            pass
        try:
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(text)

    # ---- 界面设置 ----
    @property
    def settings(self) -> dict:
        return self.data["settings"]

    def get_setting(self, key: str, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key: str, value):
        self.settings[key] = value
        self.save()

    # ---- 分类管理 ----
    @property
    def categories(self) -> list:
        return self.data["categories"]

    def add_category(self, name: str) -> bool:
        name = name.strip()
        if not name or name in self.categories:
            return False
        self.categories.append(name)
        self.save()
        return True

    def rename_category(self, old: str, new: str) -> bool:
        """重命名分类，同时更新已归属的项目；失败返回 False。"""
        new = (new or "").strip()
        if not new or new == old or new in self.categories:
            return False
        if old not in self.categories:
            return False
        self.categories[self.categories.index(old)] = new
        for key, val in self.data["assignments"].items():
            if val == old:
                self.data["assignments"][key] = new
        self.save()
        return True

    def remove_category(self, name: str):
        if name in self.categories:
            self.categories.remove(name)
        # 该分类下的项目回到未分类
        for key in [k for k, v in self.data["assignments"].items() if v == name]:
            del self.data["assignments"][key]
        self.save()

    # ---------------- 分配管理 ----------------
    def assign(self, path: str, category: str):
        """把某个桌面项（按路径）归到分类。"""
        if category in self.categories:
            self.data["assignments"][item_key(path)] = category
            self.save()

    def unassign(self, path: str):
        self.data["assignments"].pop(item_key(path), None)
        self.data["assignments"].pop(os.path.basename(path), None)  # 旧 key
        self.save()

    def get_category(self, path: str, name: str = "") -> str:
        """查某个桌面项的分类；顺手把旧版「按文件名」的归类迁移成按路径。"""
        key = item_key(path)
        got = self.data["assignments"].get(key)
        if not got and name and name in self.data["assignments"]:
            got = self.data["assignments"].pop(name)   # 老数据升级
            self.data["assignments"][key] = got
            self.save()
        return got or ""

    def category_counts(self, items) -> dict:
        """分类计数的唯一事实来源：{分类名: 项目数}。

        首页磁贴、分类弹窗、分类页分布条、统计页进度，全部从这里取数，
        杜绝「同一份数据两处给出互相否定的答案」——此前首页靠
        get_category 从扫描结果解析（路径对不上就全归 0），分类弹窗却
        直接数 assignments 原值（照旧显示），两者打架。

        这里统一走 get_category：对每个扫描项按路径解析分类（顺手把
        旧版文件名 key 迁移成路径 key），只统计「能对应当前扫描结果」
        的归类，与首页 / 分类页看到的磁贴数量严格一致。
        """
        counts = {}
        for it in items:
            path = getattr(it, "path", it)
            name = getattr(it, "name", None) or os.path.basename(path)
            cat = self.get_category(path, name)
            if cat:
                counts[cat] = counts.get(cat, 0) + 1
        return counts

    def assign_batch(self, paths, category: str) -> int:
        """批量归类（一次 save），返回成功条数。"""
        if category not in self.categories:
            return 0
        n = 0
        for p in paths:
            self.data["assignments"][item_key(p)] = category
            n += 1
        if n:
            self.save()
        return n

    def unassign_batch(self, paths) -> int:
        n = 0
        for p in paths:
            if self.data["assignments"].pop(item_key(p), None) is not None:
                n += 1
        if n:
            self.save()
        return n

    def restore_batch(self, changes) -> int:
        """把一批归类还原成各自原来的样子，一次 save。

        :param changes: [(path, old_category)]；old 为空字符串表示原本未分类
                        （要把它从 assignments 里摘掉，而不是写成空分类名）。

        为什么单独做而不是复用 assign_batch / unassign_batch：那样要按「原来
        有没有分类」分成两组、调两次 save，中间任一次失败就留下半改状态。
        撤销是「把话说回去」的操作，必须一次落盘。
        """
        n = 0
        for path, old in (changes or ()):
            if not path:
                continue
            key = item_key(path)
            if old:
                self.data["assignments"][key] = old
            else:
                self.data["assignments"].pop(key, None)
            n += 1
        if n:
            self.save()
        return n

    def migrate_assignments(self, items) -> int:
        """扫描后调用：把旧版「文件名 key」批量换成路径 key，返回迁移条数。"""
        moved = 0
        for it in items:
            path = getattr(it, "path", it)
            name = getattr(it, "name", None) or os.path.basename(path)
            if name in self.data["assignments"]:
                key = item_key(path)
                self.data["assignments"].setdefault(key,
                                                    self.data["assignments"].pop(name))
                moved += 1
        if moved:
            self.data["assign_key_version"] = ASSIGN_KEY_VERSION
            self.save()
        return moved

    def prune_assignments(self, alive_paths) -> int:
        """清掉指向已不存在文件的归类（改名/移动/删除后留下的死条目）。

        只清理「看起来像路径」的 key，旧版文件名 key 不动（等迁移处理）。
        返回清理条数。

        护栏：alive 为空时直接跳过——扫描失败（桌面被 OneDrive 接管 /
        暂时不可读）和「桌面真的空了」无法区分，宁可留着死条目，也不能
        把用户多年积累的归类一锅端（误删立即落盘，只能靠 .bak 救）。
        """
        if not alive_paths and self.data["assignments"]:
            return 0
        alive = set(item_key(p) for p in alive_paths)
        dead = [k for k in self.data["assignments"]
                if os.path.isabs(k) and k not in alive]
        for k in dead:
            del self.data["assignments"][k]
        if dead:
            self.save()
        return len(dead)

    def reconcile_assignments(self, items) -> int:
        """扫描后调用：把「路径对不上当前扫描结果」的归类尽量救回来。

        打包 exe 的 _config_dir 是 sys.executable 目录、桌面被 OneDrive
        重定向、路径大小写差异，都会让 assignments 里的 key 跟这次扫描
        出来的 item_key 对不上——表现就是首页磁贴全归 0（未归类），
        而分类弹窗数原值照旧显示，两边自相矛盾。

        策略（拒绝静默失效）：
          1. 先把还能按路径精确命中的 key 认领走；
          2. 剩下的 key 按 basename 尝试重关联（文件被移动 / 重命名后，
            路径变了但文件名还在，就能找回来）；
          3. 仍对不上的，计入 self.unresolved_count 并留一句说明，UI
             据此显式提示「N 项待重新关联」，而不是静默显示 0。
        返回成功重关联的条数。
        """
        # 精确命中集合
        alive_by_key = {}
        for it in items:
            path = getattr(it, "path", it)
            alive_by_key[item_key(path)] = it
        # 按 basename 建立索引（用于模糊重关联；同名取第一个）
        alive_by_name = {}
        for it in items:
            path = getattr(it, "path", it)
            name = getattr(it, "name", None) or os.path.basename(path)
            alive_by_name.setdefault(os.path.normcase(name), it)

        unresolved = 0
        relinked = 0
        for k in list(self.data["assignments"].keys()):
            if k in alive_by_key:
                continue                     # 已精确命中，无需处理
            name = os.path.basename(k)
            target = alive_by_name.get(os.path.normcase(name))
            if target is not None:
                # 按 basename 重关联：新 key = 目标项的真实路径 key
                new_key = item_key(getattr(target, "path", target))
                val = self.data["assignments"].pop(k)
                self.data["assignments"].setdefault(new_key, val)
                relinked += 1
            else:
                # 连 basename 都对不上：真正的「待重新关联」死条目
                unresolved += 1

        self.unresolved_count = unresolved
        if unresolved:
            self.unresolved_note = (f"有 {unresolved} 项归类无法对应到当前桌面"
                                    "项目，已保留待重新关联")
        else:
            self.unresolved_note = ""
        if relinked:
            self.save()
        return relinked

    # ---- 专属倒计时（倒数日）----
    @property
    def countdowns(self) -> list:
        return self.data["countdowns"]

    def add_countdown(self, title: str, date: str, note: str = "",
                      repeat: bool = False) -> str:
        """新增一条倒计时，返回它的 id。"""
        cid = "cd%d" % int(time.time() * 1000)
        # 保证 id 唯一（同一毫秒内连续创建时）
        while any(c.get("id") == cid for c in self.countdowns):
            cid += "x"
        self.countdowns.append({
            "id": cid,
            "title": title.strip(),
            "date": date,
            "note": (note or "").strip(),
            "repeat": bool(repeat),
            "created": time.strftime("%Y-%m-%d"),
        })
        self.save()
        return cid

    def update_countdown(self, cid: str, **fields) -> bool:
        """更新一条倒计时的字段（title / date / note / repeat）。"""
        for item in self.countdowns:
            if item.get("id") == cid:
                for key, val in fields.items():
                    if key in ("title", "date", "note"):
                        item[key] = (val or "").strip() if key != "date" else val
                    elif key == "repeat":
                        item[key] = bool(val)
                self.save()
                return True
        return False

    def remove_countdown(self, cid: str) -> bool:
        for i, item in enumerate(self.countdowns):
            if item.get("id") == cid:
                self.countdowns.pop(i)
                self.save()
                return True
        return False

    def get_countdown(self, cid: str):
        for item in self.countdowns:
            if item.get("id") == cid:
                return item
        return None

    # ---- 番茄钟（状态持久化 + 专注统计）----
    def save_pomodoro(self, state):
        """把进行中的番茄钟落盘（start/pause/resume/阶段切换时调用）。

        state 为 None 表示结束并清掉。重启后据此恢复计时，退出不再丢。
        """
        self.data["settings"]["pomodoro"] = state
        self.save()

    def record_pomo(self, minutes: int):
        """记一轮完成的专注：轮数 +1、累计分钟增加。"""
        st = self.data["settings"].get("pomo_stats")
        if not isinstance(st, dict):
            st = {}
        try:
            st["sessions"] = int(st.get("sessions") or 0) + 1
            st["focus_minutes"] = int(st.get("focus_minutes") or 0) + int(minutes)
        except (TypeError, ValueError):
            st = {"sessions": 1, "focus_minutes": int(minutes or 0)}
        self.data["settings"]["pomo_stats"] = st
        self.save()

    def replace_all(self, data: dict) -> bool:
        """整体替换配置（导入用）：校验 + 补全字段后落盘。

        只接受 dict；返回是否成功（非法结构返回 False，调用方提示用户）。
        """
        if not isinstance(data, dict):
            return False
        self.data = self._fill(json.loads(json.dumps(data)))
        self.save()
        return True

    # ---- 日程计划（时间管理）----
    @property
    def plans(self) -> list:
        return self.data["plans"]

    def add_plan(self, title: str, date: str = "", note: str = "") -> str:
        """新增一条日程计划，返回它的 id。"""
        pid = "pl%d" % int(time.time() * 1000)
        while any(p.get("id") == pid for p in self.plans):
            pid += "x"
        self.plans.append({
            "id": pid,
            "title": title.strip(),
            "date": date or "",
            "note": (note or "").strip(),
            "done": False,
            "done_at": "",
            "created": time.strftime("%Y-%m-%d"),
        })
        self.save()
        return pid

    def update_plan(self, pid: str, **fields) -> bool:
        """更新一条计划：title / date / note 文本字段，done 布尔。

        done 由 False 翻成 True 时自动记 done_at（今天），方便之后
        按完成时间排序；反向（重做）时清空。
        """
        for item in self.plans:
            if item.get("id") == pid:
                for key, val in fields.items():
                    if key in ("title", "note"):
                        item[key] = (val or "").strip()
                    elif key == "date":
                        item[key] = val or ""
                    elif key == "done":
                        was = bool(item.get("done"))
                        item[key] = bool(val)
                        if item[key] and not was:
                            item["done_at"] = time.strftime("%Y-%m-%d")
                        elif was and not item[key]:
                            item["done_at"] = ""
                self.save()
                return True
        return False

    def remove_plan(self, pid: str) -> bool:
        for i, item in enumerate(self.plans):
            if item.get("id") == pid:
                self.plans.pop(i)
                self.save()
                return True
        return False

    def get_plan(self, pid: str):
        for item in self.plans:
            if item.get("id") == pid:
                return item
        return None

    def move_plan(self, pid: str, before_pid: str = None) -> bool:
        """把一条计划挪到 before_pid 之前（None 表示挪到末尾）。

        用户手动拖过一次排序后就开启 plans_manual_order：此后列表按
        手动顺序展示，不再按「逾期 → 今天 → 未来」智能排序，直到配置
        里的这个开关被清掉。
        """
        item = self.get_plan(pid)
        if item is None:
            return False
        self.plans.remove(item)
        for i, other in enumerate(self.plans):
            if other.get("id") == before_pid:
                self.plans.insert(i, item)
                break
        else:
            self.plans.append(item)
        self.data["plans_manual_order"] = True
        self.save()
        return True
