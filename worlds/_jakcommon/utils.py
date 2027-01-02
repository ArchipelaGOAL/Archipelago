import os
from dataclasses import dataclass
from enum import StrEnum
from functools import cache

from Utils import user_path


@cache
def user_data_path(game_id: str, filename: str) -> str:
    """
    Wrapper for Utils.user_path for jak1 related user data.

    This avoids permission issues when Archipelago is installed in
    system-owned locations (e.g. /opt).
    """
    _user_path = user_path()  # Uses Utils user path for consistency across worlds
    data_path = os.path.join(_user_path, "data", game_id)  # Custom folder structure
    os.makedirs(data_path, exist_ok=True)  # Makes sure it exists
    return os.path.join(data_path, filename)


class OpenGoalGame(StrEnum):
    """
    Definition of each game and some useful properties.
    """
    JAK_1 = "Jak and Daxter: The Precursor Legacy"
    JAK_2 = "Jak II"
    JAK_3 = "Jak 3"
    JAK_X = "Jak X: Combat Racing"

    @property
    def game_id(self) -> str:
        return self.name.lower().replace("_", "")

    @property
    def long_name(self) -> str:
        return self.value

    @property
    def short_name(self) -> str:
        return self.value.split(":")[0]

    @property
    def pascal_name(self) -> str:
        return self.short_name.title().replace(" ", "")

    @property
    def repl_port(self) -> int:
        return {
            self.JAK_1: 8181,
            self.JAK_2: 8182,
            self.JAK_3: 8183,
            self.JAK_X: 8184,
        }[self]


@dataclass
class JsonMessageData:
    """
    Dataclass used to send Archipelago JSON messages to an OpenGoal game, indicating who found what items.
    """
    my_item_name: str | None = None
    my_item_finder: str | None = None
    their_item_name: str | None = None
    their_item_owner: str | None = None


# These are all the allowed characters that OpenGOAL games can display in their character fonts.
ALLOWED_CHARACTERS = frozenset({
    "0", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "A", "B", "C", "D", "E", "F", "G", "H", "I", "J",
    "K", "L", "M", "N", "O", "P", "Q", "R", "S", "T",
    "U", "V", "W", "X", "Y", "Z", "a", "b", "c", "d",
    "e", "f", "g", "h", "i", "j", "k", "l", "m", "n",
    "o", "p", "q", "r", "s", "t", "u", "v", "w", "x",
    "y", "z", " ", "!", ":", ",", ".", "/", "?", "-",
    "=", "+", "'", "(", ")", "\""
})