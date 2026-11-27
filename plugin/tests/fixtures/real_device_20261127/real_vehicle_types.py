# -*- coding: utf-8 -*-
"""真机证据驱动的车型对象桩（fixture）。

依据（2026-11-27 真机 game.log SPECIMEN）：
- `vinfo['vehicleType']` 实测 repr = `<items.vehicles.VehicleDescriptor object at 0x...>`；
- 0.1.0 旧实现取 `.type` 后得到 `<items.vehicles.VehicleType object at 0x...>`（写进 tank 的 bug）。

因此下面复刻「VehicleDescriptor.type -> VehicleType.type -> VehicleTypeDescriptor」对象链；
链上 `userString`（本地化名）/`name`（内部名）属 WG 客户端社区通用 API【推断】，
0.1.1 的 SPECIMEN v2 会打印真实属性链，待可选复验确认。

本文件只用于单测，不进入 mod 包。
"""


class VehicleTypeDescriptor(object):
    """车型描述符（本地化名/内部名所在的典型对象）。"""

    def __init__(self, user_string="", name="", short_name=""):
        if user_string:
            self.userString = user_string
        if name:
            self.name = name
        if short_name:
            self.shortName = short_name


class VehicleType(object):
    """车型类型对象；`.type` 指向描述符（社区 API 惯例）。"""

    def __init__(self, descriptor=None):
        self.type = descriptor if descriptor is not None else VehicleTypeDescriptor()


class VehicleDescriptor(object):
    """真机实测类：`arena.vehicles[vid]['vehicleType']`。"""

    def __init__(self, vehicle_type=None):
        self.type = vehicle_type if vehicle_type is not None else VehicleType()


def make_vehicle_descriptor(user_string="", internal_name="", short_name=""):
    """构造真机同形态的对象链。"""
    return VehicleDescriptor(VehicleType(VehicleTypeDescriptor(user_string, internal_name, short_name)))
