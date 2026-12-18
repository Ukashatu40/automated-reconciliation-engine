# src/recon/samples/story.py
"""Six weeks in the life of the reconciliation desk: the demonstration data.

The golden data (generator.py) plants one of everything on a single Thursday, which is right
for a gate and wrong for a demonstration: every exception is raised at the same minute and is
overdue by the time anyone looks. This module builds the opposite: ordinary trading days, one
after the other, in which most payments match, a few go wrong in ordinary ways, and two days
go badly wrong.

  * a statement that arrives in a new layout (B4.1) and is re-sent later that morning
  * a settlement batch the bank sends twice (B4.4)

Everything is synthetic and a pure function of (end, business_days, seed). No real company,
person, account or payment appears. story_player.py runs it through the engine.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from recon.calendar import default_calendar
from recon.config.models import BankConfig
from recon.config.registry import load_bank_configs
from recon.samples.entries import Entry, signed_total, write_camt, write_csv, write_mt940
from recon.samples.generator import SampleFile

DEFAULT_BUSINESS_DAYS = 30
MIN_BUSINESS_DAYS = 12
_MORNING_RUN = timedelta(hours=1)  # 01:00 UTC, 06:30 in India: before the desk opens
_OPENING_MINOR = 250_000_000_00

# Ledger entries per bank on an ordinary day.
_VOLUME = {"HDFC": 60, "SBI": 44, "ICICI": 40, "AXIS": 36, "KOTAK": 24, "YESB": 16, "INDB": 14}
_STATEMENT = {"AXIS": "mt940", "SBI": "mt940", "KOTAK": "camt"}  # the rest send CSV
_MISREAD, _PAISA_OFF = 0.03, 0.04  # cumulative shares of ordinary payments
_REFUNDS = 0.12
_BAD_RATE_DAY = 5  # of every eight
_RATES = {"USD": "83.40", "GBP": "105.60", "EUR": "90.10", "AED": "22.70"}

_MERCHANTS = (
    "Anvika Textiles", "Bluepeak Electronics", "Coastline Foods", "Dhruva Pharmacy",
    "Eastgate Books", "Fernhill Furniture", "Girnar Tea House", "Harbour Optics",
    "Indigo Lane Apparel", "Juniper Home Stores", "Kaveri Agro", "Lotus Kitchenware",
    "Maple Street Toys", "Nilgiri Coffee Works", "Orchard Fresh", "Palash Handlooms",
    "Quartz Cycles", "Rivermark Travel", "Saffron Sweets", "Terrace Garden Supply",
    "Umber Leather", "Varuna Aquatics", "Willow Stationers", "Yamuna Print House",
)  # fmt: skip
# Payers with a pattern of their own, so that their usual amounts stay usual.
_EXPORTER = ("Meridian Exports LLP", 400_000_00)
_INSTALMENTS = ("Crestline Wholesale Pvt Ltd", 90_000_00)
_MARKETPLACE = ("Tulsi Marketplace Pvt Ltd", 60_000_00)
_SUFFIXES = ("Pvt Ltd", "LLP", "Traders")
_REF_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True, slots=True)
class LateFile:
    """A file that turns up after the morning run, and prompts another run for its bank."""

    file: SampleFile
    at: datetime


@dataclass(frozen=True, slots=True)
class StoryDay:
    day: date  # the booking day of the transactions
    run_at: datetime  # the next business morning, when they are reconciled
    files: tuple[SampleFile, ...]
    late: tuple[LateFile, ...] = ()


@dataclass(frozen=True, slots=True)
class Story:
    days: tuple[StoryDay, ...]
    fx_rates_csv: str
    format_change_day: date
    duplicate_batch_day: date


def build_story(
    end: datetime, *, business_days: int = DEFAULT_BUSINESS_DAYS, seed: int = 20260918
) -> Story:
    """The last day's reconciliation runs at `end`; earlier days run on the morning after."""
    if end.tzinfo is None:
        raise ValueError("end must be timezone-aware")
    if business_days < MIN_BUSINESS_DAYS:
        raise ValueError(f"a story needs at least {MIN_BUSINESS_DAYS} business days")
    return _Teller(end.astimezone(UTC), business_days, seed).tell()


def _business_days_before(end: date, count: int) -> list[date]:
    calendar = default_calendar()
    days: list[date] = []
    day = end
    while len(days) < count:
        day -= timedelta(days=1)
        if calendar.is_business_day(day):
            days.append(day)
    return days[::-1]


@dataclass(slots=True)
class _Book:
    """What one bank's two files will say about one day."""

    ledger: list[Entry] = field(default_factory=list)
    statement: list[Entry] = field(default_factory=list)
    foreign: list[Entry] = field(default_factory=list)
    corrupt: list[int] = field(default_factory=list)

    def both(self, ledger: Entry, statement: Entry) -> None:
        self.ledger.append(ledger)
        self.statement.append(statement)


class _Teller:
    def __init__(self, end: datetime, business_days: int, seed: int) -> None:
        self.rng = random.Random(seed)
        self.end = end
        self.days = _business_days_before(end.date(), business_days)
        self.banks: dict[str, BankConfig] = load_bank_configs()
        self.merchants = {
            bank: [
                (f"{name} {self.rng.choice(_SUFFIXES)}", self.rng.randrange(1_800_00, 160_000_00))
                for name in self.rng.sample(_MERCHANTS, max(8, volume // 3))
            ]
            for bank, volume in _VOLUME.items()
        }
        self.balance = dict.fromkeys((*_VOLUME, "KOTAK_USD"), _OPENING_MINOR)
        # Entries one side will only book on the next business day.
        self.carried: dict[str, _Book] = {bank: _Book() for bank in _VOLUME}
        self.format_change = self.days[-9]
        self.duplicate_batch = self.days[-MIN_BUSINESS_DAYS + 1]

    def tell(self) -> Story:
        rates = {c: Decimal(r) for c, r in _RATES.items()}
        days = [self._day(i, day, rates) for i, day in enumerate(self.days)]
        return Story(tuple(days), self._fx_csv(), self.format_change, self.duplicate_batch)

    # -- one day ----------------------------------------------------------

    def _day(self, index: int, day: date, rates: dict[str, Decimal]) -> StoryDay:
        last = index == len(self.days) - 1
        run_at = self.end if last else self._morning(self.days[index + 1])
        files: list[SampleFile] = []
        late: list[LateFile] = []
        for bank in _VOLUME:
            carried, self.carried[bank] = self.carried[bank], _Book()
            book = _Book(list(carried.ledger), list(carried.statement))
            self._ordinary(bank, day, book)
            self._trouble(bank, day, index, book)
            if bank == "KOTAK":
                self._foreign(day, index, book, rates["USD"])
            self.rng.shuffle(book.ledger)
            ledger = write_csv(self.banks[bank], book.ledger)
            files.append(
                SampleFile(
                    f"ledger_{bank.lower()}_{day:%Y%m%d}.csv", bank, "INTERNAL", "CSV", ledger
                )
            )
            statement = self._statement(bank, day, book)
            if bank == "ICICI" and day == self.format_change:
                files.append(_renamed_columns(statement, self.banks[bank]))
                late.append(LateFile(statement, run_at + timedelta(hours=2, minutes=25)))
            else:
                files.append(statement)
            if bank == "HDFC" and day == self.duplicate_batch:
                files.append(_sent_again(statement))
            if book.foreign:
                files.append(self._usd_statement(day, book.foreign))
        return StoryDay(day, run_at, tuple(files), tuple(late))

    def _morning(self, day: date) -> datetime:
        midnight = datetime(day.year, day.month, day.day, tzinfo=UTC)
        return midnight + _MORNING_RUN + timedelta(minutes=self.rng.randrange(0, 12))

    def _ordinary(self, bank: str, day: date, book: _Book) -> None:
        busier = {0: 1.15, 4: 1.1}.get(day.weekday(), 1.0)  # Mondays and Fridays
        count = round(_VOLUME[bank] * busier * self.rng.uniform(0.9, 1.08))
        names = self.merchants[bank]
        for n in range(count):
            entry = self._payment(bank, day, names[n % len(names)])
            roll = self.rng.random()
            if roll < _MISREAD:  # the bank appends a letter to the reference
                book.both(entry, _with(entry, ref=entry.ref + self.rng.choice("XYZ")))
            elif roll < _PAISA_OFF:  # a rounding difference of one paisa
                book.both(entry, _with(entry, amount_minor=entry.amount_minor + 1))
            else:
                book.both(entry, entry)

    # -- what goes wrong ----------------------------------------------------

    def _trouble(self, bank: str, day: date, index: int, book: _Book) -> None:
        for wanted_bank, every, offset, plant in self._calendar_of_trouble():
            if bank == wanted_bank and index % every == offset:
                plant(bank, day, book)

    def _calendar_of_trouble(
        self,
    ) -> tuple[tuple[str, int, int, Callable[[str, date, _Book], None]], ...]:
        """(bank, every n business days, starting at, what happens). The last day of the
        default thirty has index 29, and is meant to leave a varied queue behind."""
        return (
            ("HDFC", 1, 0, self._bank_is_late),
            ("SBI", 1, 0, self._bank_is_late),
            ("INDB", 3, 2, self._bank_is_late),
            ("ICICI", 1, 0, self._ledger_is_late),
            ("AXIS", 4, 1, self._ledger_is_late),
            ("HDFC", 10, 9, self._never_arrives),
            ("HDFC", 1, 0, self._fee),
            ("ICICI", 2, 0, self._fee),
            ("HDFC", 2, 1, self._typed_wrong),
            ("ICICI", 3, 2, self._typed_wrong),
            ("YESB", 4, 1, self._typed_wrong),
            ("HDFC", 3, 2, self._reference_garbled),
            ("INDB", 3, 2, self._reference_garbled),
            ("AXIS", 1, 0, self._no_name_to_confirm),
            ("HDFC", 4, 1, self._look_alike),
            ("ICICI", 7, 1, self._look_alike),
            ("SBI", 3, 2, self._no_name_to_confirm),
            ("HDFC", 2, 0, self._reference_cut),
            ("HDFC", 4, 3, self._posted_twice),
            ("ICICI", 8, 5, self._listed_twice),
            ("HDFC", 14, 1, self._wrong_direction),
            ("YESB", 3, 1, self._around_midnight),
            ("KOTAK", 5, 4, self._slow_settlement),
            ("SBI", 7, 1, self._reversal_waiting),
            ("HDFC", 12, 5, self._on_hold),
            ("ICICI", 6, 5, self._unreadable_row),
            ("HDFC", 3, 1, self._split),
            ("HDFC", 3, 2, self._netted),
            ("SBI", 15, 14, self._unusually_large),
        )

    def _bank_is_late(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.ledger.append(entry)
        self.carried[bank].statement.append(entry)

    def _ledger_is_late(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.statement.append(entry)
        self.carried[bank].ledger.append(entry)

    def _never_arrives(self, bank: str, day: date, book: _Book) -> None:
        book.ledger.append(self._payment(bank, day))

    def _fee(self, bank: str, day: date, book: _Book) -> None:
        schedule = self.banks[bank].fee_schedule
        assert schedule is not None
        entry = _with(self._payment(bank, day), direction="CR")
        fee = schedule.fixed_minor + int(entry.amount_minor * schedule.percent / 100)
        book.both(entry, _with(entry, amount_minor=entry.amount_minor - fee))

    def _typed_wrong(self, bank: str, day: date, book: _Book) -> None:
        """Two digits of the amount changed places when the ledger was keyed."""
        entry = self._payment(bank, day)
        book.both(entry, _with(entry, amount_minor=_swap_digits(entry.amount_minor)))

    def _reference_garbled(self, bank: str, day: date, book: _Book) -> None:
        """Two characters wrong and the payer's name abbreviated."""
        entry = self._payment(bank, day)
        garbled = entry.ref[:5] + self.rng.choice("QZ") + entry.ref[6:9] + "7" + entry.ref[10:]
        short = (entry.counterparty or "").split()[0]
        book.both(entry, _with(entry, ref=garbled, counterparty=short))

    def _no_name_to_confirm(self, bank: str, day: date, book: _Book) -> None:
        """MT940 carries no payer name, so a digit off in the reference needs a person."""
        entry = self._payment(bank, day)
        stem, said = entry.ref[:-1], entry.narration or ""
        ledger, bank_side = (
            _with(entry, ref=stem + digit, narration=said.replace(entry.ref, stem + digit))
            for digit in "83"
        )
        book.both(ledger, bank_side)

    def _look_alike(self, bank: str, day: date, book: _Book) -> None:
        """Two payments of the same amount by the same payer, one seen by each side so far. The
        engine proposes them as one; the invoice numbers say they are two."""
        ours = _with(
            self._payment(bank, day), narration=f"Invoice {self.rng.randrange(2000, 9000)}"
        )
        theirs = _with(
            ours,
            ref=ours.ref[:4] + self.rng.choice("KM") + ours.ref[5:8] + "5" + ours.ref[9:],
            narration=f"Invoice {self.rng.randrange(2000, 9000)}",
        )
        book.both(ours, theirs)
        self.carried[bank].both(theirs, ours)

    def _reference_cut(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        long_ref = entry.ref + self._random(8)
        book.both(_with(entry, ref=long_ref), _with(entry, ref=long_ref[:16]))

    def _posted_twice(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.ledger += [entry, entry]
        book.statement.append(entry)

    def _listed_twice(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.ledger.append(entry)
        book.statement += [entry, entry]

    def _wrong_direction(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.both(entry, _with(entry, direction="DR" if entry.direction == "CR" else "CR"))

    def _around_midnight(self, bank: str, day: date, book: _Book) -> None:
        entry = _with(self._payment(bank, day), time="23:45")
        book.both(entry, _with(entry, day=day + timedelta(days=1), time="00:10"))

    def _slow_settlement(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        settled = default_calendar().add_business_days(day, 4)
        book.both(entry, _with(entry, settle_day=settled))

    def _reversal_waiting(self, bank: str, day: date, book: _Book) -> None:
        entry = self._payment(bank, day)
        book.ledger.append(
            _with(entry, direction="DR", narration=f"REVERSAL of payment {entry.ref}")
        )

    def _on_hold(self, bank: str, day: date, book: _Book) -> None:
        book.statement.append(
            _with(self._payment(bank, day), narration="AML HOLD placed by the bank")
        )

    def _unreadable_row(self, bank: str, day: date, book: _Book) -> None:
        book.statement.append(self._payment(bank, day))
        book.corrupt.append(len(book.statement))

    def _split(self, bank: str, day: date, book: _Book) -> None:
        whole = _with(self._payment(bank, day, _INSTALMENTS), direction="CR")
        first = whole.amount_minor // 3
        parts = [first, first + 1_25, whole.amount_minor - 2 * first - 1_25]
        book.ledger.append(whole)
        book.statement += [
            _with(whole, ref=f"{whole.ref}-{i}", amount_minor=part)
            for i, part in enumerate(parts, 1)
        ]

    def _netted(self, bank: str, day: date, book: _Book) -> None:
        net = _with(self._payment(bank, day, _MARKETPLACE), direction="CR")
        items = [self._amount(_MARKETPLACE[1] // 4) for _ in range(4)]
        book.ledger += [
            _with(net, ref=f"{net.ref}-{i:02d}", amount_minor=item)
            for i, item in enumerate(items, 1)
        ]
        book.statement.append(_with(net, amount_minor=sum(items)))

    def _unusually_large(self, bank: str, day: date, book: _Book) -> None:
        """Both sides agree, so matching is content; only the payer's history objects."""
        name, typical = self.merchants[bank][0]
        entry = _with(self._payment(bank, day), counterparty=name, amount_minor=typical * 30)
        book.both(entry, entry)

    def _foreign(self, day: date, index: int, book: _Book, usd: Decimal) -> None:
        """Dollar settlements of rupee invoices. One in eight days the bank's rate is far off."""
        for n in range(2):
            entry = self._payment("KOTAK", day, _EXPORTER)
            dollars = self.rng.randrange(3_000_00, 6_500_00)
            off = Decimal("1.06") if (index % 8 == _BAD_RATE_DAY and n == 0) else Decimal("1.004")
            rupees = int(dollars * usd * off)
            book.ledger.append(_with(entry, direction="CR", amount_minor=rupees))
            book.foreign.append(_with(entry, direction="CR", amount_minor=dollars, currency="USD"))

    # -- files --------------------------------------------------------------

    def _statement(self, bank: str, day: date, book: _Book) -> SampleFile:
        config = self.banks[bank]
        opening = self.balance[bank]
        self.balance[bank] += signed_total(book.statement)
        stem = f"{bank.lower()}_statement_{day:%Y%m%d}"
        kind = _STATEMENT.get(bank, "csv")
        if kind == "mt940":
            assert config.mt940 is not None
            content = write_mt940(
                book.statement,
                decimal_separator=config.mt940.decimal_separator,
                account=f"{bank}0001234567",
                statement_no=f"{day.timetuple().tm_yday:05d}/001",
                opening_minor=opening,
            )
            return SampleFile(f"{stem}.sta", bank, "EXTERNAL", "MT940", content)
        if kind == "camt":
            content = write_camt(
                book.statement,
                currency="INR",
                account=f"IN00{bank}1234567890",
                statement_id=f"STMT-{day:%Y%m%d}",
                opening_minor=opening,
            )
            return SampleFile(f"{stem}.xml", bank, "EXTERNAL", "CAMT053", content)
        content = write_csv(config, book.statement, corrupt_lines=book.corrupt)
        return SampleFile(f"{stem}.csv", bank, "EXTERNAL", "CSV", content)

    def _usd_statement(self, day: date, entries: list[Entry]) -> SampleFile:
        opening = self.balance["KOTAK_USD"]
        self.balance["KOTAK_USD"] += signed_total(entries)
        content = write_camt(
            entries,
            currency="USD",
            account="IN00KOTAK9876543210",
            statement_id=f"STMT-USD-{day:%Y%m%d}",
            opening_minor=opening,
        )
        return SampleFile(
            f"kotak_statement_usd_{day:%Y%m%d}.xml", "KOTAK", "EXTERNAL", "CAMT053", content
        )

    def _fx_csv(self) -> str:
        """Reference rates for every calendar day, moving a little each day."""
        lines = ["date,currency,rate,source"]
        day = self.days[0] - timedelta(days=3)
        wobble = random.Random(len(self.days))
        while day <= self.end.date():
            for currency, rate in _RATES.items():
                moved = Decimal(rate) * (1 + Decimal(wobble.randrange(-30, 31)) / 10_000)
                lines.append(f"{day.isoformat()},{currency},{moved:.4f},RBI")
            day += timedelta(days=1)
        return "\n".join(lines) + "\n"

    # -- small parts ----------------------------------------------------------

    def _payment(self, bank: str, day: date, merchant: tuple[str, int] | None = None) -> Entry:
        name, typical = merchant or self.rng.choice(self.merchants[bank])
        refund = self.rng.random() < _REFUNDS
        ref = self._random(12)
        return Entry(
            ref=ref,
            day=day,
            amount_minor=self._amount(typical // 4 if refund else typical),
            direction="DR" if refund else "CR",
            counterparty=name,
            narration=f"{'Refund' if refund else 'Settlement'} {ref}",
            time=f"{self.rng.randrange(9, 21):02d}:{self.rng.randrange(60):02d}",
        )

    def _amount(self, typical: int) -> int:
        rupees = int(typical * self.rng.uniform(0.6, 1.4)) // 100
        return rupees * 100 + self.rng.choice((0, 0, 0, 25, 50, 75, 99))

    def _random(self, length: int) -> str:
        """References are random, not sequential: neighbours that differ by one digit would
        (rightly) be offered to a person as possible typing errors (AE-37)."""
        return "".join(self.rng.choice(_REF_ALPHABET) for _ in range(length))


def _with(entry: Entry, **changes: object) -> Entry:
    values = {name: getattr(entry, name) for name in Entry.__slots__}
    return Entry(**(values | changes))


def _swap_digits(amount_minor: int) -> int:
    """The first pair of unequal neighbouring rupee digits, exchanged: 18,450 becomes 81,450."""
    digits = list(str(amount_minor))
    for i in range(1, len(digits) - 3):
        if digits[i] != digits[i + 1]:
            digits[i], digits[i + 1] = digits[i + 1], digits[i]
            return int("".join(digits))
    return amount_minor + 900_00


def _renamed_columns(file: SampleFile, config: BankConfig) -> SampleFile:
    """B4.1: the bank renames its amount column and adds two it never mentioned."""
    assert config.csv is not None
    amount = config.csv.column_mapping["amount"]
    header, _, rows = file.content.partition("\n")
    changed = header.replace(amount, "Gross Amount") + ",Tax Deducted,Net Amount"
    body = "\n".join(f"{row},0.00,0.00" for row in rows.splitlines())
    return SampleFile(file.name, file.bank, file.source, file.format_type, f"{changed}\n{body}\n")


def _sent_again(file: SampleFile) -> SampleFile:
    """B4.4: the same batch under another name. A trailing blank line is enough to change the
    hash, so the file-level check passes and the settlement-level one has to catch it."""
    name = file.name.replace(".csv", "_R2.csv")
    return SampleFile(name, file.bank, file.source, file.format_type, file.content + "\n")


def story_fingerprint(story: Story) -> str:
    """One hash over every file, for proving that a seed rebuilds the same story."""
    digest = hashlib.sha256(story.fx_rates_csv.encode())
    for day in story.days:
        for file in (*day.files, *(item.file for item in day.late)):
            digest.update(f"{file.name}:{file.sha256}".encode())
    return digest.hexdigest()
