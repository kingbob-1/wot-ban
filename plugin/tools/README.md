# 构建工具（项目内）

## tools/py27 —— Python 2.7.18 便携解压（仅构建 mod 的 pyc 用）

游戏客户端 `win64\python27.dll` 为 **2.7.18**、`.pyc` magic `03f30d0a`；打包 mod 的 `.pyc`
必须用同版本 Python 编译。工作区共享 runtime 是 3.12，不能用来编译 2.7 字节码，因此本目录
放一份**官方 Python 2.7.18 的解压副本**（不安装、不写注册表、不动系统 PATH）：

- 来源：`http://www.python.org/ftp/python/2.7.18/python-2.7.18.amd64.msi`（20,598,784 B，官方站点）
- 获取方式：`msiexec /a python-2.7.18.amd64.msi /qn TARGETDIR=<本目录>\py27`
  （administrative install = 只解压；`tools/_download/` 保留了原始 msi 便于复核/重建）
- 用法：`tools\py27\python.exe -V` 应输出 `Python 2.7.18`；由 `scripts\build_wotmod.py` 调用

> 删除说明：该目录属于构建缓存，可删（删除后需按上面方式重新解压；不影响已构建产物与 mod 源码）。
> `tools/_download/` 里的 msi 也可删；本文件即重建说明。
