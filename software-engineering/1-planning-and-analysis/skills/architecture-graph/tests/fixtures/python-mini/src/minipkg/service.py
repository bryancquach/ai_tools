from minipkg import Model
from .core import utils as u


class Service:
    def build(self):
        return Model(), u.slugify("A B")

    def run(self):
        from .heavy import crunch
        return crunch()
