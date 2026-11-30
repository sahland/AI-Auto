"""Provider-independent token usage representation."""

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    total_tokens: int = 0

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)

            if type(value) is not int or value < 0:
                raise ValueError("Invalid token counter")

        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("Invalid cached input")

        if self.reasoning_output_tokens > self.output_tokens:
            raise ValueError("Invalid reasoning output")

    @classmethod
    def from_mapping(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid usage mapping")

        names = tuple(field.name for field in fields(cls))

        if any(name not in data for name in names):
            raise ValueError("Missing token counter")

        return cls(**{
            name: data[name] for name in names
        })

    def __add__(self, other):
        if not isinstance(other, Usage):
            return NotImplemented

        return Usage(**{
            field.name:
                getattr(self, field.name)
                + getattr(other, field.name)
            for field in fields(self)
        })

    @property
    def uncached_input_tokens(self):
        return self.input_tokens - self.cached_input_tokens

    @property
    def cache_hit_ratio(self):
        if self.input_tokens == 0:
            return None

        return self.cached_input_tokens / self.input_tokens

    def difference(self, other):
        return {
            field.name:
                getattr(self, field.name)
                - getattr(other, field.name)
            for field in fields(self)
        }
