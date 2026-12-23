import abc

CONSTANT = 3


def helper():
    return 1


class BaseModel(abc.ABC):
    @abc.abstractmethod
    def key(self):
        ...
