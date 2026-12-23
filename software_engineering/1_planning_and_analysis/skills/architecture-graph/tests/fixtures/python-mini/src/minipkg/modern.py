from .core.utils import slugify

type Slug = str


def describe(x):
    match x:
        case 1:
            return slugify("one")
    return None
