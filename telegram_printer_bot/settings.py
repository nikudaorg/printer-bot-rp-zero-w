from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class PrintSettings:
    copies: int = 1
    manual_duplex: bool = False
    paper: str = "A4"
    fit_to_page: bool = True

    @classmethod
    def defaults(cls, paper: str = "A4") -> "PrintSettings":
        return cls(paper=paper)

    @classmethod
    def from_dict(cls, data: dict[str, Any], paper: str = "A4") -> "PrintSettings":
        defaults = cls.defaults(paper)
        values = asdict(defaults)
        values.update({key: data[key] for key in values if key in data})
        values["copies"] = max(1, min(20, int(values["copies"])))
        values["paper"] = str(values["paper"])
        values["manual_duplex"] = bool(values["manual_duplex"])
        values["fit_to_page"] = bool(values["fit_to_page"])
        return cls(**values)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_default(self, paper: str = "A4") -> bool:
        return self == self.defaults(paper)

    def summary(self, default_paper: str = "A4") -> str:
        parts = [
            f"Copies: {self.copies}",
            f"Duplex: {'manual' if self.manual_duplex else 'off'}",
            f"Paper: {self.paper}",
            f"Fit: {'on' if self.fit_to_page else 'off'}",
        ]
        prefix = ""
        if not self.is_default(default_paper):
            prefix = "⚠️ Settings are different from the default ones.\n"
        return prefix + "\n".join(parts)
