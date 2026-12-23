from typing import TYPE_CHECKING

from .base import BaseModel

if TYPE_CHECKING:
    from ..service import Service


class Model(BaseModel):
    def key(self):
        return 1

    def owner(self) -> "Service":
        return None
