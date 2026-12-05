"""The language type and the English/Spanish template catalog.

Split from :mod:`scheduling.language` so modules that language itself relies
on (such as the validation-message texts) can use :class:`Catalog` without an
import cycle. ``scheduling.language`` re-exports both names, and every other
module keeps importing them from there.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Lang = Literal["en", "es"]


@dataclass(frozen=True)
class Catalog:
    """One area's student-facing templates, in English and Spanish.

    Templates use :meth:`str.format` fields; both languages of a key must use
    the same ``{fields}`` (a test checks every catalog for this). English is
    the original wording, so English output never changes.
    """

    en: Mapping[str, str]
    es: Mapping[str, str]

    def text(self, lang: Lang, key: str, **fields: object) -> str:
        """Return template ``key`` in ``lang`` with ``fields`` filled in."""
        if lang != "es":
            return self.en[key].format(**fields)
        return self.es[key].format(**fields)
