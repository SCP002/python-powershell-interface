"""PowerShell in this process through pythonnet, with a host that prints to the console through rich."""

import os
import pathlib
import shutil
import types
from typing import Any, Self, overload

import pwinput
import pythonnet
import rich.console
import rich.markup
import rich.progress
import rich.style
import rich.text

# PowerShell 7 on .NET Core instead, with the .NET Runtime installed (winget install Microsoft.DotNet.Runtime.9):
# pythonnet.load("coreclr")
# _AUTOMATION_DIR = pathlib.Path(os.environ["ProgramFiles"]) / "PowerShell" / "7"

# Windows PowerShell 5.1 on .NET Framework
pythonnet.load("netfx")
_AUTOMATION_DIR = (
    pathlib.Path(os.environ["WinDir"]) / "Microsoft.NET" / "assembly" / "GAC_MSIL" / "System.Management.Automation"
)

_AUTOMATION_DLL_FILE = next(_AUTOMATION_DIR.rglob("System.Management.Automation.dll"), None)
if _AUTOMATION_DLL_FILE is None:
    raise FileNotFoundError(f"System.Management.Automation.dll not found in {_AUTOMATION_DIR}")

import clr

clr.AddReference(str(_AUTOMATION_DLL_FILE))

import System
import System.Management.Automation.Host
import System.Management.Automation.Runspaces
from System import ConsoleColor
from System.Collections.Generic import (
    Dictionary,
)
from System.Collections.ObjectModel import (
    Collection,
)
from System.Globalization import CultureInfo
from System.Management.Automation import (
    ErrorRecord,
    ProgressRecord,
    ProgressRecordType,
    PSCredential,
    PSCredentialTypes,
    PSCredentialUIOptions,
    PSObject,
    RuntimeException,
)
from System.Management.Automation.Host import (
    BufferCell,
    BufferCellType,
    ChoiceDescription,
    ControlKeyStates,
    Coordinates,
    FieldDescription,
    KeyInfo,
    PSHostUserInterface,
    ReadKeyOptions,
    Rectangle,
    Size,
)
from System.Security import SecureString

# Rich colors of the standard console palette
_RICH_COLOR_BY_CONSOLE_COLOR: dict[ConsoleColor, str] = {
    ConsoleColor.Black: "black",
    ConsoleColor.DarkBlue: "blue",
    ConsoleColor.DarkGreen: "green",
    ConsoleColor.DarkCyan: "cyan",
    ConsoleColor.DarkRed: "red",
    ConsoleColor.DarkMagenta: "magenta",
    ConsoleColor.DarkYellow: "yellow",
    ConsoleColor.Gray: "white",
    ConsoleColor.DarkGray: "bright_black",
    ConsoleColor.Blue: "bright_blue",
    ConsoleColor.Green: "bright_green",
    ConsoleColor.Cyan: "bright_cyan",
    ConsoleColor.Red: "bright_red",
    ConsoleColor.Magenta: "bright_magenta",
    ConsoleColor.Yellow: "bright_yellow",
    ConsoleColor.White: "bright_white",
}


class CustomPSHost(System.Management.Automation.Host.PSHost):
    """PowerShell host for PowerShell."""

    __namespace__ = "System.Management.Automation.Host"

    def __init__(self, ui: CustomPSHostUI) -> None:
        self._ui = ui
        self._name = "PythonPSHost"
        self._version = System.Version(1, 0)
        self._instance_id = System.Guid.NewGuid()
        self._debugger_enabled = False

    def get_CurrentCulture(self) -> CultureInfo:
        return CultureInfo.CurrentCulture

    def get_CurrentUICulture(self) -> CultureInfo:
        return CultureInfo.CurrentUICulture

    def get_DebuggerEnabled(self) -> bool:
        return self._debugger_enabled

    def get_InstanceId(self) -> System.Guid:
        return self._instance_id

    def get_Name(self) -> str:
        return self._name

    def get_PrivateData(self) -> None:
        return None

    def get_UI(self) -> PSHostUserInterface:
        return self._ui

    def get_Version(self) -> System.Version:
        return self._version

    def EnterNestedPrompt(self) -> None:
        pass

    def ExitNestedPrompt(self) -> None:
        pass

    def NotifyBeginApplication(self) -> None:
        pass

    def NotifyEndApplication(self) -> None:
        pass

    def SetShouldExit(self, exit_code: int) -> None:
        pass


class CustomPSHostUI(System.Management.Automation.Host.PSHostUserInterface):
    """User interface of the host: prompts in the console, output and progress through rich."""

    __namespace__ = "System.Management.Automation.Host"

    def __init__(self) -> None:
        super().__init__()
        self._raw_ui = CustomPSHostRawUserInterface()
        self._supports_virtual_terminal = False
        self._err_console = rich.console.Console(stderr=True)
        self._progress: rich.progress.Progress | None = None
        # (source ID, activity ID) of a progress record -> rich task
        self._progress_tasks: dict[tuple[int, int], rich.progress.TaskID] = {}

    def get_RawUI(self) -> CustomPSHostRawUserInterface:
        return self._raw_ui

    def get_SupportsVirtualTerminal(self) -> bool:
        return self._supports_virtual_terminal

    def Prompt(
        self,
        caption: str | None,
        message: str | None,
        descriptions: list[FieldDescription],
    ) -> Dictionary[str, PSObject]:
        self._write_header(caption, message)

        results = Dictionary[str, PSObject]()
        for desc in descriptions:
            prompt = f"{desc.Name}: "
            if desc.HelpMessage:
                prompt = f"{desc.Name} ({desc.HelpMessage}): "
            if desc.ParameterTypeName == "SecureString":
                secure_str = self._read_secure_string(prompt)
                results.Add(desc.Name, PSObject(secure_str))
            else:
                user_input = input(prompt)
                results.Add(desc.Name, PSObject(user_input))
        return results

    def PromptForChoice(
        self,
        caption: str | None,
        message: str | None,
        choices: list[ChoiceDescription],
        default_choice: int,
    ) -> int:
        self._write_header(caption, message)

        # A label marks its hotkey with an ampersand, such as "&Yes"
        hotkeys: dict[str, int] = {}
        labels: list[str] = []
        for idx, choice in enumerate(choices):
            label: str = choice.Label
            amp_idx = label.find("&")
            if 0 <= amp_idx < len(label) - 1:
                hotkeys[label[amp_idx + 1].upper()] = idx
                label = label[:amp_idx] + label[amp_idx + 1 :]
            labels.append(label)
            line = f"[{idx}] {label}"
            if choice.HelpMessage:
                line += f" - {choice.HelpMessage}"
            self._write(line, end="\n")

        # -1: no default
        has_default = 0 <= default_choice < len(choices)
        prompt = f"Choice [{labels[default_choice]}]: " if has_default else "Choice: "
        while True:
            user_input = input(prompt).strip()
            if not user_input and has_default:
                return default_choice
            if user_input.upper() in hotkeys:
                return hotkeys[user_input.upper()]
            if user_input.isdigit() and int(user_input) < len(choices):
                return int(user_input)
            self._write("Invalid choice. Please try again.", end="\n")

    @overload
    def PromptForCredential(self, caption: str, message: str, user_name: str, target_name: str) -> PSCredential: ...

    @overload
    def PromptForCredential(
        self,
        caption: str,
        message: str,
        user_name: str,
        target_name: str,
        allowed_credential_types: PSCredentialTypes,
        options: PSCredentialUIOptions,
    ) -> PSCredential: ...

    def PromptForCredential(
        self,
        caption: str,
        message: str,
        user_name: str,
        target_name: str,
        allowed_credential_types: PSCredentialTypes | None = None,
        options: PSCredentialUIOptions | None = None,
    ) -> PSCredential:
        self._write_header(caption, message)

        if user_name:
            self._write(f"User: {user_name}", end="\n")
        else:
            user_name = input("User: ")

        password = self._read_secure_string("Password: ")
        return PSCredential(user_name, password)

    def ReadLine(self) -> str:
        return input()

    def ReadLineAsSecureString(self) -> SecureString:
        return self._read_secure_string("")

    @overload
    def Write(self, value: str) -> None: ...

    @overload
    def Write(self, fg_color: ConsoleColor, bg_color: ConsoleColor, value: str) -> None: ...

    def Write(self, *args: Any) -> None:  # type: ignore[misc]
        nargs = len(args)
        if nargs == 1:
            self._write(args[0])
        elif nargs == 3:
            self._write(args[2], style=self._get_rich_style(args[0], args[1]))
        else:
            raise TypeError(f"Write takes 1 or 3 arguments, got {nargs}")

    def WriteDebugLine(self, message: str) -> None:
        self._write(f"DEBUG: {message}", style="yellow", end="\n")

    def WriteErrorLine(self, message: str) -> None:
        self._write(f"ERROR: {message}", style="bright_red", end="\n", console=self._err_console)

    @overload
    def WriteLine(self) -> None: ...

    @overload
    def WriteLine(self, value: str) -> None: ...

    @overload
    def WriteLine(self, fg_color: ConsoleColor, bg_color: ConsoleColor, value: str) -> None: ...

    def WriteLine(self, *args: Any) -> None:  # type: ignore[misc]
        nargs = len(args)
        if nargs == 0:
            self._write("", end="\n")
        elif nargs == 1:
            self._write(args[0], end="\n")
        elif nargs == 3:
            self._write(args[2], style=self._get_rich_style(args[0], args[1]), end="\n")
        else:
            raise TypeError(f"WriteLine takes 0, 1, or 3 arguments, got {nargs}")

    def WriteProgress(self, source_id: int, record: ProgressRecord) -> None:
        key: tuple[int, int] = (source_id, record.ActivityId)
        task_id = self._progress_tasks.get(key)

        if record.RecordType == ProgressRecordType.Completed:
            if task_id is not None and self._progress is not None:
                del self._progress_tasks[key]
                self._progress.remove_task(task_id)
                if not self._progress_tasks:
                    self.stop_progress()
            return

        if self._progress is None:
            self._progress = rich.progress.Progress(transient=True, expand=True)
            self._progress.start()

        # rich parses progress descriptions as markup
        description = rich.markup.escape(record.Activity)
        if record.StatusDescription:
            description += f" - {rich.markup.escape(record.StatusDescription)}"

        # Negative: unknown
        percent: int = record.PercentComplete
        if task_id is None:
            self._progress_tasks[key] = self._progress.add_task(
                description=description,
                total=100 if percent >= 0 else None,
                completed=max(percent, 0),
            )
        elif percent >= 0:
            self._progress.update(task_id, description=description, total=100, completed=percent)
        else:
            self._progress.update(task_id, description=description)

    def WriteVerboseLine(self, message: str) -> None:
        self._write(f"VERBOSE: {message}", style="yellow", end="\n")

    def WriteWarningLine(self, message: str) -> None:
        self._write(f"WARNING: {message}", style="yellow", end="\n")

    def stop_progress(self) -> None:
        """Hide all progress bars, such as when a pipeline ended without completing them."""
        if self._progress is not None:
            self._progress.stop()
            self._progress = None
        self._progress_tasks.clear()

    def _write(
        self,
        text: str,
        style: str | rich.style.Style | None = None,
        end: str = "",
        console: rich.console.Console | None = None,
    ) -> None:
        """Print the text as is, without rich markup, highlighting or wrapping."""
        console = console or rich.get_console()
        console.print(rich.text.Text(text, style=style or ""), end=end, soft_wrap=True)
        console.file.flush()

    def _write_header(self, caption: str | None, message: str | None) -> None:
        if caption:
            self._write(caption, end="\n")
        if message:
            self._write(message, end="\n")

    def _read_secure_string(self, prompt: str) -> SecureString:
        """Read a SecureString, showing asterisks."""
        secure_str = SecureString()
        for char in pwinput.pwinput(prompt):
            secure_str.AppendChar(char)
        secure_str.MakeReadOnly()

        return secure_str

    def _get_rich_style(self, fg_color: ConsoleColor, bg_color: ConsoleColor) -> rich.style.Style:
        """Return the rich style of the colors, keeping the terminal colors for the default ones of the host."""
        fg_name = None if fg_color == self._raw_ui.get_ForegroundColor() else _RICH_COLOR_BY_CONSOLE_COLOR.get(fg_color)
        bg_name = None if bg_color == self._raw_ui.get_BackgroundColor() else _RICH_COLOR_BY_CONSOLE_COLOR.get(bg_color)
        return rich.style.Style(color=fg_name, bgcolor=bg_name)


class CustomPSHostRawUserInterface(System.Management.Automation.Host.PSHostRawUserInterface):
    """Raw user interface of the host: a console buffer kept in memory."""

    __namespace__ = "System.Management.Automation.Host"

    def __init__(self) -> None:
        columns, lines = shutil.get_terminal_size(fallback=(120, 30))

        self._background_color = ConsoleColor.Black
        self._foreground_color = ConsoleColor.White
        self._buffer_size = Size(columns, lines)
        self._window_size = Size(columns, lines)
        self._window_position = Coordinates(0, 0)
        self._cursor_position = Coordinates(0, 0)
        self._cursor_size = 1  # Percent
        self._max_window_size = Size(columns, lines)
        self._max_physical_window_size = Size(columns, lines)
        self._window_title = ""

        self._buffer: list[list[BufferCell]] = []
        self._resize_buffer()

    # pythonnet overrides .NET properties through get_ and set_ methods, not Python properties

    def get_BackgroundColor(self) -> ConsoleColor:
        return self._background_color

    def set_BackgroundColor(self, value: ConsoleColor) -> None:
        self._background_color = value

    def get_ForegroundColor(self) -> ConsoleColor:
        return self._foreground_color

    def set_ForegroundColor(self, value: ConsoleColor) -> None:
        self._foreground_color = value

    def get_BufferSize(self) -> Size:
        return self._buffer_size

    def set_BufferSize(self, value: Size) -> None:
        self._buffer_size = value
        self._resize_buffer()

    def get_WindowSize(self) -> Size:
        return self._window_size

    def set_WindowSize(self, value: Size) -> None:
        self._window_size = value

    def get_WindowPosition(self) -> Coordinates:
        return self._window_position

    def set_WindowPosition(self, value: Coordinates) -> None:
        self._window_position = value

    def get_CursorPosition(self) -> Coordinates:
        return self._cursor_position

    def set_CursorPosition(self, value: Coordinates) -> None:
        self._cursor_position = value

    def get_CursorSize(self) -> int:
        return self._cursor_size

    def set_CursorSize(self, value: int) -> None:
        if 1 <= value <= 100:
            self._cursor_size = value

    def get_MaxWindowSize(self) -> Size:
        return self._max_window_size

    def get_MaxPhysicalWindowSize(self) -> Size:
        return self._max_physical_window_size

    def get_WindowTitle(self) -> str:
        return self._window_title

    def set_WindowTitle(self, value: str) -> None:
        self._window_title = value

    def get_KeyAvailable(self) -> bool:
        return System.Console.KeyAvailable

    def FlushInputBuffer(self) -> None:
        while System.Console.KeyAvailable:
            System.Console.ReadKey(True)

    def GetBufferContents(self, rectangle: Rectangle) -> Any:
        """Return the cells of the rectangle as BufferCell[,], empty cells outside the buffer."""
        width = max(rectangle.Right - rectangle.Left + 1, 0)
        height = max(rectangle.Bottom - rectangle.Top + 1, 0)

        cell_grid = System.Array.CreateInstance(BufferCell, height, width)
        for row_idx in range(height):
            for col_idx in range(width):
                x = rectangle.Left + col_idx
                y = rectangle.Top + row_idx
                cell_grid[row_idx, col_idx] = (
                    self._buffer[y][x] if self._is_valid_position(x, y) else self._empty_cell()
                )

        return cell_grid

    @overload
    def ReadKey(self) -> KeyInfo: ...

    @overload
    def ReadKey(self, options: ReadKeyOptions) -> KeyInfo: ...

    def ReadKey(self, *args: Any) -> KeyInfo:  # type: ignore[misc]
        """Wait for a key press and return it. Takes no arguments or ReadKeyOptions."""
        nargs = len(args)

        if nargs == 0:
            key_options = ReadKeyOptions.IncludeKeyDown
        elif nargs == 1:
            key_options = args[0]
        else:
            raise TypeError("ReadKey takes 0 or 1 arguments")

        intercept = key_options.HasFlag(ReadKeyOptions.NoEcho)
        console_key_info = System.Console.ReadKey(intercept)

        control_key_state = ControlKeyStates(0)
        modifiers = console_key_info.Modifiers

        if modifiers.HasFlag(System.ConsoleModifiers.Shift):
            control_key_state |= ControlKeyStates.ShiftPressed
        if modifiers.HasFlag(System.ConsoleModifiers.Alt):
            control_key_state |= ControlKeyStates.LeftAltPressed
        if modifiers.HasFlag(System.ConsoleModifiers.Control):
            control_key_state |= ControlKeyStates.LeftCtrlPressed

        if System.Console.CapsLock:
            control_key_state |= ControlKeyStates.CapsLockOn
        if System.Console.NumberLock:
            control_key_state |= ControlKeyStates.NumLockOn

        return KeyInfo(
            int(console_key_info.Key),  # Virtual key code
            console_key_info.KeyChar,
            control_key_state,
            True,  # KeyDown
        )

    def ScrollBufferContents(
        self,
        source: Rectangle,
        destination: Coordinates,
        clip: Rectangle,
        fill: BufferCell,
    ) -> None:
        """Move the source rectangle to the destination within the clip rectangle, filling the vacated cells."""

        def in_clip(x: int, y: int) -> bool:
            return clip.Left <= x <= clip.Right and clip.Top <= y <= clip.Bottom and self._is_valid_position(x, y)

        dx = destination.X - source.Left
        dy = destination.Y - source.Top

        # Source and destination may overlap
        old_buffer = [row[:] for row in self._buffer]

        # Fill the source first, so the moved content written over it stays
        for y in range(source.Top, source.Bottom + 1):
            for x in range(source.Left, source.Right + 1):
                if in_clip(x, y):
                    self._buffer[y][x] = fill

        for y in range(source.Top, source.Bottom + 1):
            for x in range(source.Left, source.Right + 1):
                if self._is_valid_position(x, y) and in_clip(x + dx, y + dy):
                    self._buffer[y + dy][x + dx] = old_buffer[y][x]

    @overload
    def SetBufferContents(self, rectangle: Rectangle, cell: BufferCell) -> None: ...

    @overload
    def SetBufferContents(self, origin: Coordinates, contents: Any) -> None: ...

    def SetBufferContents(  # type: ignore[misc]
        self,
        arg1: Any,
        arg2: Any,
    ) -> None:
        """Fill a rectangle with a cell, or write BufferCell[,] at an origin."""
        if isinstance(arg1, Rectangle) and isinstance(arg2, BufferCell):
            self._fill_rectangle(arg1, arg2)
        elif isinstance(arg1, Coordinates) and isinstance(arg2, System.Array) and arg2.Rank == 2:
            self._write_content(arg1, arg2)
        else:
            raise TypeError("Invalid argument types for SetBufferContents")

    def _empty_cell(self) -> BufferCell:
        return BufferCell(" ", self._foreground_color, self._background_color, BufferCellType.Complete)

    def _resize_buffer(self) -> None:
        """Resize the buffer to the buffer size, keeping the cells that fit."""
        width = self._buffer_size.Width
        height = self._buffer_size.Height

        new_buffer = []
        for y in range(height):
            row = []
            for x in range(width):
                row.append(self._buffer[y][x] if self._is_valid_position(x, y) else self._empty_cell())
            new_buffer.append(row)
        self._buffer = new_buffer

    def _is_valid_position(self, x: int, y: int) -> bool:
        return (0 <= y < len(self._buffer)) and (0 <= x < len(self._buffer[0]))

    def _fill_rectangle(self, rectangle: Rectangle, fill: BufferCell) -> None:
        # All coordinates -1 mean the whole buffer, as Clear-Host does
        if rectangle.Left == rectangle.Top == rectangle.Right == rectangle.Bottom == -1:
            rectangle = Rectangle(0, 0, self._buffer_size.Width - 1, self._buffer_size.Height - 1)
            rich.get_console().clear()

        for y in range(rectangle.Top, rectangle.Bottom + 1):
            for x in range(rectangle.Left, rectangle.Right + 1):
                if self._is_valid_position(x, y):
                    self._buffer[y][x] = fill

    def _write_content(self, origin: Coordinates, contents: Any) -> None:
        for y in range(contents.GetLength(0)):
            for x in range(contents.GetLength(1)):
                pos_x = origin.X + x
                pos_y = origin.Y + y
                if self._is_valid_position(pos_x, pos_y):
                    self._buffer[pos_y][pos_x] = contents[y, x]


class PowerShellError(Exception):
    """A PowerShell command wrote errors."""

    def __init__(self, errors: list[ErrorRecord]) -> None:
        self.errors = errors
        message = "PowerShell command failed with errors:\n" + "\n".join(str(e) for e in errors)
        super().__init__(message)


class PowerShell:
    """PowerShell instance with its runspace."""

    def __init__(self) -> None:
        self._ui = CustomPSHostUI()
        host = CustomPSHost(self._ui)

        self._runspace = System.Management.Automation.Runspaces.RunspaceFactory.CreateRunspace(host)
        self._runspace.Open()

        self.pwsh = System.Management.Automation.PowerShell.Create()
        self.pwsh.Runspace = self._runspace

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        type_: type[BaseException] | None,
        value: BaseException | None,
        traceback: types.TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Release the PowerShell instance and its runspace."""
        self._ui.stop_progress()
        self.pwsh.Dispose()
        self._runspace.Dispose()

    def execute_script(self, script: str) -> Collection[PSObject]:
        """
        Run a script and return its output objects.

        Raises:
            PowerShellError: The script wrote errors, terminating or not.
        """
        self.pwsh.Commands.Clear()
        self.pwsh.Commands.AddScript(script)
        return self._invoke()

    def format_output(self, target: Collection[PSObject]) -> str:
        """Return the output objects formatted as a PowerShell console shows them."""
        if not target:
            return ""

        self.pwsh.Commands.Clear()
        self.pwsh.Commands.AddCommand("Out-String")
        formatted = self._invoke(target)

        return "".join(str(obj) for obj in formatted)

    def get_property(self, target: Collection[PSObject], property: str) -> Any:
        """
        Return a property of the first output object.

        Raises:
            ValueError: The output is empty.
            KeyError: The object has no such property.
        """
        # A script that outputs $null returns one null item
        if not target or target[0] is None:
            raise ValueError(f"Cannot get property '{property}' of empty PowerShell output")

        ps_property = target[0].Properties[property]
        if ps_property is None:
            raise KeyError(f"PowerShell output object has no property '{property}'")

        return ps_property.Value

    def get_str_property(self, target: Collection[PSObject], property: str) -> str:
        """
        Return a property of the first output object as text, as Select-Object -ExpandProperty gives it; "" for null.

        Raises:
            ValueError: The output is empty.
            KeyError: The object has no such property.
        """
        if self.get_property(target, property) is None:
            return ""

        first = Collection[PSObject]()
        first.Add(target[0])

        self.pwsh.Commands.Clear()
        self.pwsh.Commands.AddCommand("Select-Object").AddParameter("ExpandProperty", property)
        results = self._invoke(first)

        return str(results[0]) if results else ""

    def _invoke(self, input: Collection[PSObject] | None = None) -> Collection[PSObject]:
        """Run the current commands, raising PowerShellError on terminating and non-terminating errors."""
        self.pwsh.Streams.ClearStreams()
        try:
            result = self.pwsh.Invoke() if input is None else self.pwsh.Invoke(input)
        except RuntimeException as e:
            raise PowerShellError([*self.pwsh.Streams.Error, e.ErrorRecord]) from e
        finally:
            self._ui.stop_progress()

        if self.pwsh.HadErrors:
            raise PowerShellError(list(self.pwsh.Streams.Error))

        return result
