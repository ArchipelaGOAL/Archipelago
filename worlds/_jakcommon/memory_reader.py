import logging
import sys
from typing import ByteString, Callable, TypeVar
from PyMemoryEditor import OpenProcess, PyMemoryEditorError

from ctypes import _SimpleCData, Structure, Union, sizeof, c_uint64
from logging import Logger

import Utils
from .utils import OpenGoalGame

# used for the generics functions that create a struct from read memory
T = TypeVar("T", bound=Structure | Union | _SimpleCData)


class OpenGoalMemoryReader:
    """Generic base class for creating a memory reader for OpenGOAL games."""

    # Enum to be overridden by subclasses.
    game: OpenGoalGame

    # Byte string to find the AP info inside the game process, overridden by subclasses.
    marker: bytes

    # Variables to connect to the game processes.
    goal_address: int
    connected: bool = False
    initiated_connect: bool = False
    gk_process: OpenProcess | None = None

    # Logging callbacks
    # These will write to the provided logger, as well as the Client GUI with color markup.
    logger: Logger
    log_error:   Callable[[Logger, str], None] # Red
    log_warn:    Callable[[Logger, str], None] # Orange
    log_success: Callable[[Logger, str], None] # Green
    log_info:    Callable[[Logger, str], None] # White (default)

    def __init__(self,
                 log_error_callback: Callable,
                 log_warn_callback: Callable,
                 log_success_callback: Callable,
                 log_info_callback: Callable):

        self.logger = logging.getLogger(f"{self.game.pascal_name}MemoryReader")

        self.log_error = log_error_callback
        self.log_warn = log_warn_callback
        self.log_success = log_success_callback
        self.log_info = log_info_callback

    async def main_tick(self, gk_pid: int):
        if self.initiated_connect:
            await self.connect(gk_pid)
            self.initiated_connect = False

        if self.connected:
            try:
                OpenProcess(pid=gk_pid)  # Ping to see if it's alive.
                self.read_memory()       # Game specific override
            except (PyMemoryEditorError, OSError) as e:
                msg = (f"Error reading game memory! (Did the game crash?)\n"
                       f"Please close all open windows and reopen the {self.game.short_name} Client "
                       f"from the Archipelago Launcher.\n"
                       f"If the game and compiler do not restart automatically, please follow these steps:\n"
                       f"   Run the OpenGOAL Launcher, click {self.game.short_name} > Features > Mods > ArchipelaGOAL.\n"
                       f"   Then click Advanced > Play in Debug Mode.\n"
                       f"   Then click Advanced > Open REPL.\n"
                       f"   Then close and reopen the {self.game.short_name} Client from the Archipelago Launcher.")
                self.log_error(self.logger, msg)
                self.logger.error(e)
                self.connected = False
        else:
            return

    async def connect(self, gk_pid: int):
        try:
            self.gk_process = OpenProcess(pid=gk_pid)  # The GOAL Kernel
            if self.gk_process:
                self.logger.debug(f"Found the gk process: {self.gk_process.pid}")

                if Utils.is_windows or Utils.is_linux:
                    marker_addresses = list(self.gk_process.search_by_value(bytes, len(self.marker),
                                                                            self.marker, writeable_only=True))
                    if len(marker_addresses) > 0:
                        # If we don't find the marker in the first loaded module, we've failed.
                        # TODO: Verify the modulo at the end of this line will work for any length marker string.
                        goal_pointer = marker_addresses[0] + len(self.marker) + (len(self.marker) % 8)

                        # At this address is another address that contains the struct we're looking for:
                        # the game's state. From here we need to add the length in bytes for the marker
                        # and 4 bytes of padding, and the struct address is 8 bytes long (it's an uint64).
                        self.goal_address = int.from_bytes(
                            self.gk_process.read_process_memory(goal_pointer, bytes, sizeof(c_uint64)),
                            byteorder="little",
                            signed=False)
                        self.logger.debug(f"Found the archipelago memory address: 0x{self.goal_address.to_bytes(8).hex()}")
                        self.log_success(self.logger, "The Memory Reader is ready!")
                        self.connected = True
                    else:
                        self.log_error(self.logger, "Could not find the Archipelago marker address!")
                        self.connected = False

                else:
                    self.log_error(self.logger, f"Unsupported operating system: {sys.platform}!")
                    self.connected = False

            else:
                raise PyMemoryEditorError("Could not find the game process.")
        except PyMemoryEditorError as e:
            self.log_error(self.logger, str(e))
            self.logger.error(e)
            self.connected = False
            return

    async def print_status(self):
        msg = (f"{self.game.short_name} Memory Reader Status:\n"
               f"   Game process ID: {self.gk_process.pid if self.gk_process else "null"}\n"
               f"   Game state memory address: 0x{(self.goal_address if self.goal_address else 0).to_bytes(8).hex()}\n")
        self.log_info(self.logger, msg)

    def read_memory_ctypes(self, typ: type[T], addr: int) -> None | T:
        """
        Pass in an ApInfo **class** which should be a subclass of ctypes.Structure, along with an addr offset
        (optional). Returns an **instance** of your ApInfo filled with all the values read directly from game memory.
        """
        try:
            if self.gk_process:
                raw_val = self.gk_process.read_process_memory(self.goal_address + addr, bytes, sizeof(typ))
                # print(f"{_key}: {rawVal.hex()}")
                # TODO: All the ApInfo structures should end with a static 4 byte string: "end\0". Could we enforce
                #  or verify that here?
                return typ.from_buffer_copy(raw_val)
            else:
                raise PyMemoryEditorError("Could not find the game process.")

        except (PyMemoryEditorError, OSError) as e:
            msg = (f"Error reading game memory! (Did the game crash?)\n"
                   f"Please close all open windows and reopen the {self.game.short_name} Client "
                   f"from the Archipelago Launcher.\n"
                   f"If the game and compiler do not restart automatically, please follow these steps:\n"
                   f"   Run the OpenGOAL Launcher, click {self.game.short_name} > Features > Mods > ArchipelaGOAL.\n"
                   f"   Then click Advanced > Play in Debug Mode.\n"
                   f"   Then click Advanced > Open REPL.\n"
                   f"   Then close and reopen the {self.game.short_name} Client from the Archipelago Launcher.")
            self.log_error(self.logger, msg)
            self.logger.error(e)
            self.connected = False
            return None

    def read_memory(self) -> None:
        """
        Per tick memory reading goes in this method! Call read_memory_ctypes here and use the return value to check
        the state of the game.
        """
        raise NotImplementedError


class JakXMemoryReader(OpenGoalMemoryReader):
    game = OpenGoalGame.JAK_X
