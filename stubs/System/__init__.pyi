from enum import IntEnum
from typing import Any, ClassVar

from System.Management.Automation.Host import ConsoleColor as ConsoleColor

class Version:
    Major: int
    Minor: int
    Build: int
    Revision: int
    def __init__(self, major: int, minor: int, build: int | None = None, revision: int | None = None) -> None: ...

class Guid:
    @staticmethod
    def NewGuid() -> Guid: ...
    def __eq__(self, other: object) -> bool: ...

class Array:
    Rank: int
    @staticmethod
    def CreateInstance(element_type: type, *lengths: int) -> Any: ...
    def GetLength(self, dimension: int) -> int: ...

class ConsoleModifiers(IntEnum):
    Alt = 1
    Shift = 2
    Control = 4
    def HasFlag(self, flag: ConsoleModifiers) -> bool: ...

class ConsoleKeyInfo:
    Key: int
    KeyChar: str
    Modifiers: ConsoleModifiers

class Console:
    KeyAvailable: ClassVar[bool]
    CapsLock: ClassVar[bool]
    NumberLock: ClassVar[bool]
    @staticmethod
    def ReadKey(intercept: bool) -> ConsoleKeyInfo: ...
    @staticmethod
    def Clear() -> None: ...
