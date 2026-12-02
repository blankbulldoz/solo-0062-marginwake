from dataclasses import dataclass


@dataclass(frozen=True)
class Counts:
    good: int = 0
    bad: int = 0
    boundary_good: int = 0
    boundary_bad: int = 0

    @property
    def total_min(self):
        return self.good + self.bad

    @property
    def total_max(self):
        return self.total_min + self.boundary_good + self.boundary_bad

    def display(self):
        # Counts stay numeric within the per-workspace counter and point limits.
        return {'exact_good': self.good, 'exact_bad': self.bad,
                'boundary_good': self.boundary_good, 'boundary_bad': self.boundary_bad,
                'total_min': self.total_min, 'total_max': self.total_max}


def combine(evidence):
    good = bad = boundary_good = boundary_bad = 0
    for source in evidence:
        for row in source.contributions:
            if row['kind'] == 'exact':
                good += row['good']
                bad += row['bad']
            elif row['kind'] == 'boundary':
                boundary_good += row['good']
                boundary_bad += row['bad']
    return Counts(good, bad, boundary_good, boundary_bad)
