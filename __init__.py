"""ChxHx 项目根目录的包标记。

它的唯一作用是让 `python -m unittest discover -v` 在**上级目录**执行时
（例如工作区根目录）也能把 `ChxHx/tests` 递归发现出来：unittest 只会
递归进入带 `__init__.py` 的目录。

真正的发行包是 `chxhx/` 子包（见 pyproject.toml 的 packages），
本文件不参与打包，也不导出任何东西。
"""
