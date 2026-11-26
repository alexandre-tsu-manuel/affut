from .bienici import Bienici
from .cdchabitat import CdcHabitat
from .inli import Inli
from .jinka import Jinka

SOURCES = {s.name: s for s in (Bienici, Inli, CdcHabitat, Jinka)}
