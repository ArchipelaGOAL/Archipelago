import logging
import queue
import time
import struct
from logging import Logger
from queue import Queue
from typing import Callable

from PyMemoryEditor import OpenProcess, PyMemoryEditorError

import asyncio
from asyncio import StreamReader, StreamWriter, Lock

from NetUtils import NetworkItem
from .utils import OpenGoalGame, JsonMessageData, ALLOWED_CHARACTERS


class OpenGoalReplClient:
    """Generic base class for creating a REPL client for OpenGOAL games."""

    # Enum to be overridden by subclasses.
    game: OpenGoalGame

    # List of instructions that the compiler should run immediately after finding the game/repl processes, to be
    # overridden by subclasses. Paired with a list of user-friendly descriptions for each instruction.
    compile_commands: tuple[str, str]

    # Variables to handle connection and communication.
    ip: str
    port: int
    reader: StreamReader
    writer: StreamWriter
    lock: Lock
    connected: bool = False
    initiated_connect: bool = False  # Signals when user tells us to try reconnecting.
    received_deathlink: bool = False
    balanced_orbs: bool = False

    # Variables to handle the title screen and initial game connection.
    initial_item_count = -1  # Brand new games have 0 items, so initialize this to -1.
    received_initial_items = False
    processed_initial_items = False

    # The REPL client needs the REPL/compiler process running, but that process
    # also needs the game running. Therefore, the REPL client needs both running.
    gk_process: OpenProcess | None = None
    goalc_process: OpenProcess | None = None

    item_inbox: list[NetworkItem] = []
    inbox_index = 0
    json_message_queue: Queue[JsonMessageData] = queue.Queue()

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

        self.logger = logging.getLogger(f"{self.game.pascal_name}ReplClient")

        self.ip = "127.0.0.1"
        self.port = self.game.repl_port
        self.lock = asyncio.Lock()
        self.log_error = log_error_callback
        self.log_warn = log_warn_callback
        self.log_success = log_success_callback
        self.log_info = log_info_callback

    async def send_form(self, form: str, print_ok: bool = True) -> bool:
        """
        This helper function formats and sends `form` as a command to the REPL.
        ALL commands to the REPL should be sent using this function.
        """
        header = struct.pack("<II", len(form), 10)
        async with self.lock:
            self.writer.write(header + form.encode())
            await self.writer.drain()

            try:
                response_data = await asyncio.wait_for(self.reader.read(1024), timeout=120.0)
                response = response_data.decode()
            except asyncio.TimeoutError:
                self.log_error(self.logger, f"Timed out while waiting for REPL response to {form}")
                return False

            if "OK!" in response:
                if print_ok:
                    self.logger.debug(response)
                return True
            else:
                self.log_error(self.logger, f"Unexpected response from Compiler: {response}")
                return False

    async def print_status(self):
        gc_proc_id = str(self.goalc_process.pid) if self.goalc_process else "None"
        gk_proc_id = str(self.gk_process.pid) if self.gk_process else "None"
        msg = (f"{self.game.short_name} Compiler Status:\n"
               f"   Compiler process ID: {gc_proc_id}\n"
               f"   Game process ID: {gk_proc_id}\n")
        try:
            if self.reader and self.writer:
                addr = self.writer.get_extra_info("peername")
                addr = str(addr) if addr else "None"
                msg += f"   Game websocket: {addr}\n"
                await self.send_form("(sound-play \"menu-close\")", print_ok=False)
        except ConnectionResetError:
            msg += f"   Connection to the game was lost or reset!"

        last_item = str(getattr(self.item_inbox[self.inbox_index], "item")) if self.inbox_index else "None"
        msg += f"   Last item received: {last_item}\n"
        msg += f"   Did you hear the success audio cue?"
        self.log_info(self.logger, msg)

    @staticmethod
    def sanitize_game_text(text: str) -> str:
        """
        To properly display in-game text:
        - It must be a valid character from the ALLOWED_CHARACTERS list.
        - All lowercase letters must be uppercase.
        - It must be wrapped in double quotes (for the REPL command).
        - Single quotes must be replaced - GOAL uses invisible ASCII character 0x12.
        - Double quotes must be prepended with a backslash to escape it.
        We also only allotted 32 bytes to each string in OpenGOAL, so we must truncate.
        """
        result = "".join([c if c in ALLOWED_CHARACTERS else "?" for c in text[:32]]).upper()
        result = result.replace("'", "\\c12")
        result = result.replace("\"", "\\\"")
        return f"\"{result}\""

    @staticmethod
    def sanitize_file_text(text: str) -> str:
        """
        Like sanitize_game_text, but the settings file will NOT allow any whitespace in the slot_name or slot_seed data.
        And don't replace any chars with "?" for good measure.
        """
        allowed_chars_no_extras = ALLOWED_CHARACTERS - {" ", "'", "(", ")", "\""}
        result = "".join([c if c in allowed_chars_no_extras else "" for c in text[:16]]).upper()
        return f"\"{result}\""

    def queue_game_text(self, my_item_name, my_item_finder, their_item_name, their_item_owner):
        """
        Pushes a JsonMessageData object to the message queue to be processed during the repl main_tick.
        """
        self.json_message_queue.put(JsonMessageData(my_item_name, my_item_finder, their_item_name, their_item_owner))

    async def main_tick(self, gk_pid: int, goalc_pid: int):
        if self.initiated_connect:
            await self.connect(gk_pid, goalc_pid)
            self.initiated_connect = False

        if self.connected:
            try:
                OpenProcess(pid=gk_pid)
            except PyMemoryEditorError as e:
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
            try:
                OpenProcess(pid=goalc_pid)
            except PyMemoryEditorError as e:
                msg = (f"Error sending data to compiler! (Did the compiler crash?)\n"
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

        # When connecting the game to the AP server on the title screen, we may be processing items from starting
        # inventory or items received in an async game. Once we have caught up to the initial count, tell the player
        # that we are ready to start. New items may even come in during the title screen, so if we go over the count,
        # we should still send the ready signal.
        if not self.processed_initial_items:
            if self.inbox_index >= self.initial_item_count >= 0:
                self.processed_initial_items = True
                await self.send_connection_status("ready")

        # Receive Items from AP. receive_item() will update the inbox index
        if len(self.item_inbox) > self.inbox_index:
            await self.receive_item()

        if self.received_deathlink:
            await self.receive_deathlink()
            self.received_deathlink = False

        # Progressively empty the queue during each tick
        # if text messages happen to be too slow we could pool dequeuing here,
        # but it'd slow down the ItemReceived message during release
        if not self.json_message_queue.empty():
            json_txt_data = self.json_message_queue.get_nowait()
            await self.write_game_text(json_txt_data)

    async def send_connection_status(self, status: str) -> bool:
        ok = await self.send_form(f"(ap-set-connection-status! (connection-status {status}))")
        if ok:
            self.logger.debug(f"Connection Status {status} set!")
        else:
            self.log_error(self.logger, f"Connection Status {status} failed to set!")
        return ok

    async def connect(self, gk_pid: int, goalc_pid: int):
        try:
            self.gk_process = OpenProcess(pid=gk_pid)  # The GOAL Kernel
            self.logger.debug("Found the gk process: " + str(self.gk_process.pid))
        except PyMemoryEditorError as e:
            self.log_error(self.logger, "Could not find the game process.")
            self.logger.error(e)
            return

        try:
            self.goalc_process = OpenProcess(pid=goalc_pid)  # The GOAL Compiler and REPL
            self.logger.debug("Found the goalc process: " + str(self.goalc_process.pid))
        except PyMemoryEditorError as e:
            self.log_error(self.logger, "Could not find the compiler process.")
            self.logger.error(e)
            return

        try:
            self.reader, self.writer = await asyncio.open_connection(self.ip, self.port)
            time.sleep(1)
            connect_data = await self.reader.read(1024)
            welcome_message = connect_data.decode()

            # Should be the OpenGOAL welcome message (ignore version number).
            if "Connected to OpenGOAL" and "nREPL!" in welcome_message:
                self.logger.debug(welcome_message)
            else:
                self.log_error(self.logger,
                               f"Unable to connect to Compiler websocket: unexpected welcome message "
                               f"\"{welcome_message}\"")
        except ConnectionRefusedError as e:
            self.log_error(self.logger, f"Unable to connect to Compiler websocket: {e.strerror}")
            return

        if self.reader and self.writer:
            total = len(self.compile_commands)

            for i in range(0, total):
                command, description = self.compile_commands[i]

                self.log_info(self.logger, f"[{i + 1}/{total}] {description}")
                if not await self.send_form(command, print_ok=False):
                    self.log_error(self.logger, f"Error on Step {i + 1}: {description}")
                    self.connected = False
                    return

                await asyncio.sleep(0.5)
                self.connected = True

        if self.connected:
            self.log_success(self.logger, "The Compiler is ready!")

    async def receive_item(self):
        """
        Function to receive any kind of item(s) from the archipelago server. Each game has different items that need
        to be handled differently. This function should end by setting self.inbox_index to len(self.item_inbox) to
        avoid receiving the same item twice.
        """
        raise NotImplementedError

    async def receive_deathlink(self) -> bool:
        """
        Function to receive deathlink signals and process them. Each game may handle this differently depending on
        available death animations.
        """
        raise NotImplementedError

    async def write_game_text(self, data: JsonMessageData):
        """
        Function to send item sent/item received messages to the game. Each game may define their messenger system
        differently, or handle different item types differently.
        """
        raise NotImplementedError
