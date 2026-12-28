import os
import datetime
import itertools
from urllib.parse import urlparse, parse_qsl
from zoneinfo import ZoneInfo
from flask import Flask, abort, render_template, request, url_for, redirect, jsonify
from flask_sqlalchemy import SQLAlchemy

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql import func


basedir = os.path.abspath(os.path.dirname(__file__))

db_path = os.environ.get('DATABASE_PATH', os.path.join(basedir, 'database.db'))
os.makedirs(os.path.dirname(db_path), exist_ok=True)

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{db_path}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

todo = SQLAlchemy(app)

# "Today" must be the household's day, not the server's (Docker defaults to UTC).
# Set TZ (e.g. America/New_York) in the Dockerfile or compose file.
LOCAL_TZ = ZoneInfo(os.environ['TZ']) if os.environ.get('TZ') else None

# Series with no end date are filled in this far ahead, and topped up as time
# passes. Every occurrence is a row, so the more frequent, the shorter.
OPEN_SERIES_HORIZON_DAYS = {
    'daily': 365,
    'weekly': 3 * 365,
    'bi-weekly': 3 * 365,
    'monthly': 3 * 365,
    'yearly': 10 * 366,
}
OPEN_SERIES_TOP_UP_DAYS = 30


def local_today():
    return datetime.datetime.now(LOCAL_TZ).date()


def start_of_day(day):
    return datetime.datetime.combine(day, datetime.time())


class Todo(todo.Model):
    id = todo.Column(todo.Integer, primary_key=True)
    title = todo.Column(todo.String(100), nullable=False)
    description = todo.Column(todo.String(100), nullable=False)

    date = todo.Column(todo.DateTime(timezone=True), nullable=True)
    time = todo.Column(todo.Time, nullable=True)

    reoccuring_rate = todo.Column(todo.String(100), nullable=True)

    done = todo.Column(todo.Boolean, default=False, nullable=False)

    series_id = todo.Column(todo.Integer, nullable=True)
    # None with a reoccuring_rate means the series repeats forever.
    repeat_until = todo.Column(todo.DateTime(timezone=True), nullable=True)

    # bio = todo.Column(todo.Text)

    def __repr__(self):
        return f'<ID: {self.id} Title: {self.title} Description: {self.description} Date: {self.date} Time: {self.time} Reoccuring_Rate: {self.reoccuring_rate}>'


def todo_sort_key(t):
    """Soonest first; on the same day, timed todos before untimed ones."""
    return (t.date, t.time is None, t.time or datetime.time.min, t.id)


class Event(todo.Model):
    id = todo.Column(todo.Integer, primary_key=True)
    title = todo.Column(todo.String(100), nullable=False)
    description = todo.Column(todo.String(100), nullable=False)

    date = todo.Column(todo.DateTime(timezone=True), nullable=False)
    time = todo.Column(todo.Time, nullable=True)

    reoccuring_rate = todo.Column(todo.String(100), nullable=True)

    series_id = todo.Column(todo.Integer, nullable=True)
    # None with a reoccuring_rate means the series repeats forever.
    repeat_until = todo.Column(todo.DateTime(timezone=True), nullable=True)

    # Days the event runs past its first one; 0 is a one-day event. A length
    # rather than an end date, so it holds for every occurrence of a series.
    extra_days = todo.Column(todo.Integer, nullable=False, default=0, server_default='0')

    @property
    def first_day(self):
        return self.date.date()

    @property
    def last_day(self):
        return self.first_day + datetime.timedelta(days=self.extra_days)

    def __repr__(self):
        return f'<Event {self.id} {self.title} {self.date} {self.time}>'


def add_column_if_missing(table, column, definition):
    """create_all() never alters existing tables, so new columns are added by
    hand. Returns True if the column was missing."""
    if column in {c['name'] for c in inspect(todo.engine).get_columns(table)}:
        return False
    try:
        with todo.engine.begin() as conn:
            conn.execute(text(f'ALTER TABLE {table} ADD COLUMN {column} {definition}'))
    except OperationalError as error:
        # Another worker process got there first.
        if 'duplicate column' not in str(error):
            raise
    return True


def add_missing_columns():
    """Existing multi-row series get their last date as the end date. A one-row
    "series" was created by the old bug where a blank end date meant one
    occurrence, so it is left open-ended and will now actually repeat."""
    add_column_if_missing('event', 'extra_days', 'INTEGER NOT NULL DEFAULT 0')
    for table in ('todo', 'event'):
        if not add_column_if_missing(table, 'repeat_until', 'DATETIME'):
            continue
        with todo.engine.begin() as conn:
            conn.execute(text(f'''
                UPDATE {table} SET repeat_until = (
                    SELECT MAX(s.date) FROM {table} s WHERE s.series_id = {table}.series_id)
                WHERE series_id IS NOT NULL
                  AND (SELECT COUNT(*) FROM {table} s WHERE s.series_id = {table}.series_id) > 1
            '''))


with app.app_context():
    todo.create_all()
    add_missing_columns()

def data_version():
    """Changes whenever the database is written to, by any worker process,
    and survives restarts. A string, because JavaScript numbers can't hold
    a nanosecond timestamp exactly."""
    return str(os.stat(db_path).st_mtime_ns)

@app.context_processor
def inject_data_version():
    return {'data_version': data_version(), 'server_today': local_today().isoformat()}

@app.get('/api/version')
def api_version():
    # today lets open pages notice midnight and reload onto the new day.
    return jsonify(version=data_version(), today=local_today().isoformat())

@app.template_filter('nice_time')
def nice_time(value):
    """15:00 -> '3:00 PM'."""
    return f"{value.hour % 12 or 12}:{value.minute:02d} {'AM' if value.hour < 12 else 'PM'}"

@app.template_filter('short_time')
def short_time(value):
    """15:00 -> '3p', 15:30 -> '3:30p'. For the narrow calendar boxes."""
    minutes = f':{value.minute:02d}' if value.minute else ''
    return f"{value.hour % 12 or 12}{minutes}{'a' if value.hour < 12 else 'p'}"

@app.template_filter('nice_date')
def nice_date(value):
    """'Today', 'Tomorrow', 'Yesterday', else 'Sun, Dec 27' (plus the year if it isn't this year)."""
    day = value.date() if isinstance(value, datetime.datetime) else value
    today = local_today()
    relative = {0: 'Today', 1: 'Tomorrow', -1: 'Yesterday'}.get((day - today).days)
    if relative:
        return relative
    text_date = f"{day.strftime('%a, %b')} {day.day}"
    return text_date if day.year == today.year else f'{text_date}, {day.year}'

def back_to_page(**params):
    """Redirect after a form post to the calendar view the user was on, keeping
    its ?date= so jumping ahead and then adding something doesn't snap back."""
    referrer = urlparse(request.referrer or '')
    if referrer.netloc == request.host:
        view_date = dict(parse_qsl(referrer.query)).get('date')
        if view_date:
            params.setdefault('date', view_date)
    return redirect(url_for('index', **params))

def get_weekday(date):
    if date is None:
        return None
    if date.weekday() == 6:  # Sunday
        return 0
    return date.weekday() + 1  # Monday is 1, Tuesday is 2, ..., Saturday is 6

def get_start_of_week(date):
    if date is None:
        return None
    weekday = get_weekday(date)
    start_of_week = date - datetime.timedelta(days=weekday)
    return start_of_week

# How much the page starts with; scrolling near either end fetches more.
CALENDAR_WEEKS_EACH_SIDE = 28
MAX_WEEKS_PER_REQUEST = 520

def build_weeks(first_day, count):
    """`count` weeks of seven days, starting with the week containing first_day."""
    start = get_start_of_week(first_day)
    return [[start + datetime.timedelta(weeks=w, days=d) for d in range(7)] for w in range(count)]

def build_weeks_around(center):
    """The weeks the calendar starts with: CALENDAR_WEEKS_EACH_SIDE either side
    of the week containing `center`. The middle week is the one scrolled to."""
    return build_weeks(center - datetime.timedelta(weeks=CALENDAR_WEEKS_EACH_SIDE),
                       2 * CALENDAR_WEEKS_EACH_SIDE + 1)

def current_occurrence_dates():
    """For each repeating todo series, the date of its current occurrence: the
    latest one on or before today. Occurrences before it were missed and are
    skipped (hidden, not deleted), so a missed daily todo doesn't pile up."""
    rows = (todo.session.query(Todo.series_id, func.max(Todo.date))
            .filter(Todo.series_id != None,
                    Todo.reoccuring_rate != None,
                    Todo.reoccuring_rate != '',
                    Todo.date <= start_of_day(local_today()))
            .group_by(Todo.series_id)
            .all())
    return dict(rows)

def open_dated_todos():
    """Not-done todos with a date, minus skipped missed occurrences, soonest first."""
    current = current_occurrence_dates()
    todos = [t for t in Todo.query.filter(Todo.date != None, Todo.done == False).all()
             if not (t.reoccuring_rate and t.series_id in current and t.date < current[t.series_id])]
    return sorted(todos, key=todo_sort_key)

def calendar_day_sort_key(item):
    """Within a calendar day: all-day items first, then by time."""
    return (item.time is not None, item.time or datetime.time.min, item.id)

def build_todos_by_date():
    todos_by_date = {}
    for t in open_dated_todos():
        todos_by_date.setdefault(t.date.date(), []).append(t)
    for todos in todos_by_date.values():
        todos.sort(key=calendar_day_sort_key)
    return todos_by_date

# Multi-day bars stacked in one week before the rest fall back to plain daily entries.
MAX_BAR_LANES = 3

def build_calendar_rows(weeks):
    """Everything the template needs to draw each week: its days, the one-day
    events on each day, and the bars for multi-day events. A bar is cut at the
    week's edges and placed in the first lane that is free for its days."""
    rows = {week[0]: {'days': week, 'bars': [], 'events': {day: [] for day in week},
                      'lanes': {day: 0 for day in week}, 'dialogs': []} for week in weeks}
    window_start, window_end = weeks[0][0], weeks[-1][-1]
    one_week = datetime.timedelta(weeks=1)

    # Longer events first on the same start day, so they get the top lanes.
    for e in sorted(Event.query.all(), key=lambda e: (e.date, -e.extra_days, e.id)):
        start, end = max(e.first_day, window_start), min(e.last_day, window_end)
        week_start = get_start_of_week(start)
        while start <= end and week_start <= end:
            row = rows[week_start]
            row['dialogs'].append(e)
            days = [day for day in row['days'] if e.first_day <= day <= e.last_day]
            taken = {bar['lane'] for bar in row['bars']
                     if bar['days'][0] <= days[-1] and bar['days'][-1] >= days[0]}
            lane = next((n for n in range(MAX_BAR_LANES) if n not in taken), None)
            if e.extra_days and lane is not None:
                row['bars'].append({'event': e, 'days': days, 'lane': lane,
                                    'column': get_weekday(days[0]) + 1,
                                    'starts': days[0] == e.first_day, 'ends': days[-1] == e.last_day})
                for day in days:
                    row['lanes'][day] = max(row['lanes'][day], lane + 1)
            else:
                for day in days:
                    row['events'][day].append(e)
            week_start += one_week

    for row in rows.values():
        for events in row['events'].values():
            events.sort(key=calendar_day_sort_key)
    return list(rows.values())

def normalize_reoccuring_rate(raw_value):
    return raw_value if raw_value and raw_value != 'none' else None

def add_months(start_date, months):
    month_index = start_date.month - 1 + months
    year = start_date.year + month_index // 12
    month = month_index % 12 + 1

    if month == 12:
        next_month_first = datetime.date(year + 1, 1, 1)
    else:
        next_month_first = datetime.date(year, month + 1, 1)
    last_day_of_month = (next_month_first - datetime.timedelta(days=1)).day

    day = min(start_date.day, last_day_of_month)
    return start_date.replace(year=year, month=month, day=day)

STEP_BY_INTERVAL = {
    'daily': datetime.timedelta(days=1),
    'weekly': datetime.timedelta(weeks=1),
    'bi-weekly': datetime.timedelta(weeks=2),
}
MONTHS_BY_INTERVAL = {'monthly': 1, 'yearly': 12}

def open_series_horizon(interval):
    return start_of_day(local_today() + datetime.timedelta(days=OPEN_SERIES_HORIZON_DAYS[interval]))

def generate_recurrence_dates(start_date, interval, repeat_until, after=None):
    """Model-agnostic: every occurrence of `interval` from start_date through
    repeat_until (inclusive). No repeat_until means the series never ends, so
    dates run out to the open-series horizon instead. With `after`, only dates
    later than it are returned (used to top up a series that already exists).
    Used by both Todo and Event."""
    if interval not in MONTHS_BY_INTERVAL and interval not in STEP_BY_INTERVAL:
        return [] if after else [start_date]

    end = repeat_until if repeat_until is not None else max(open_series_horizon(interval), start_date)
    dates = []
    i = 0
    while True:
        if interval in MONTHS_BY_INTERVAL:
            next_date = add_months(start_date, MONTHS_BY_INTERVAL[interval] * i)
        else:
            next_date = start_date + STEP_BY_INTERVAL[interval] * i
        if next_date > end:
            break
        if after is None or next_date > after:
            dates.append(next_date)
        i += 1

    if after is None and not dates:
        dates = [start_date]
    return dates

def add_occurrences(model, series_id, occurrence_dates, **fields):
    for occurrence_date in occurrence_dates:
        todo.session.add(model(date=occurrence_date, series_id=series_id, **fields))

def copied_fields(row):
    """What a new occurrence takes over from an existing one in its series."""
    names = ['title', 'description', 'time'] + (['extra_days'] if isinstance(row, Event) else [])
    return {name: getattr(row, name) for name in names}

def create_series(model, occurrence_dates, **shared_fields):
    """Create one row per date, all sharing a series_id (the first row's own id)."""
    series_id = None
    for occurrence_date in occurrence_dates:
        row = model(date=occurrence_date, **shared_fields)
        todo.session.add(row)
        todo.session.flush()
        if series_id is None:
            series_id = row.id
        row.series_id = series_id
    todo.session.commit()

def top_up_open_series():
    """Keep never-ending series filled out to the horizon. Runs on page load,
    but only writes when a series is within OPEN_SERIES_TOP_UP_DAYS of its
    last generated occurrence. Every row of a series shares its rate and
    repeat_until, so rows can be filtered on them directly."""
    changed = False
    for model, rate in itertools.product((Todo, Event), OPEN_SERIES_HORIZON_DAYS):
        threshold = open_series_horizon(rate) - datetime.timedelta(days=OPEN_SERIES_TOP_UP_DAYS)
        running_low = (todo.session.query(model.series_id, func.min(model.date), func.max(model.date))
                       .filter(model.series_id != None,
                               model.date != None,
                               model.reoccuring_rate == rate,
                               model.repeat_until == None)
                       .group_by(model.series_id)
                       .having(func.max(model.date) < threshold)
                       .all())
        for series_id, first_date, last_date in running_low:
            last = model.query.filter_by(series_id=series_id, date=last_date).first()
            # The rule is anchored on the first occurrence so monthly series keep
            # their day of the month (a 31st doesn't drift to the 28th after February).
            # A series that went stale is only refilled from today on, so it doesn't
            # spring a pile of overdue past occurrences.
            fill_after = max(last_date, start_of_day(local_today()) - datetime.timedelta(days=1))
            new_dates = generate_recurrence_dates(first_date, last.reoccuring_rate, None, after=fill_after)
            add_occurrences(model, series_id, new_dates, **copied_fields(last),
                            reoccuring_rate=last.reoccuring_rate, repeat_until=None)
            changed = changed or bool(new_dates)
    if changed:
        todo.session.commit()

def filter_to_next_occurrence(todos):
    """Todos already sorted soonest-first, with missed occurrences already
    skipped. Non-recurring todos always show; for a recurring series, only the
    earliest not-done occurrence shows (today's, or the next one if today's is done)."""
    result = []
    seen_series = set()
    for t in todos:
        if t.series_id is None:
            result.append(t)
        elif t.series_id not in seen_series:
            result.append(t)
            seen_series.add(t.series_id)
    return result

def parse_form_date(value):
    return datetime.datetime.strptime(value, '%Y-%m-%d') if value else None

def parse_form_time(value):
    return datetime.datetime.strptime(value, '%H:%M').time() if value else None

def parse_extra_days(form, start_date):
    """The optional end date, as days past the start. An end before the start counts as none."""
    end_date = parse_form_date(form.get('end_date'))
    return max((end_date - start_date).days, 0) if end_date and start_date else 0

def series_rows(model, row):
    if row.series_id is None:
        return [row]
    return model.query.filter_by(series_id=row.series_id).order_by(model.date).all()

def reschedule(model, row, new_date, rate, repeat_until):
    """Re-plan a series from `row` onward with a new repeat rule. Occurrences
    before `row` are kept as a finished series of their own; `row` and
    everything after it are replaced by a fresh run starting at new_date.
    A rate of None turns `row` into a one-off."""
    old_rows = series_rows(model, row)
    earlier = [r for r in old_rows if r.id != row.id and r.date < row.date]
    for r in old_rows:
        if r.id != row.id and r.date >= row.date:
            todo.session.delete(r)

    if earlier:
        # If row was the series' first occurrence, its id can't stay the old series' id.
        earlier_series_id = earlier[0].id if row.series_id == row.id else row.series_id
        earlier_end = max(r.date for r in earlier)
        for r in earlier:
            r.series_id = earlier_series_id
            r.repeat_until = earlier_end

    row.date = new_date
    row.reoccuring_rate = rate
    row.repeat_until = repeat_until if rate else None
    row.series_id = row.id
    if rate:
        later_dates = generate_recurrence_dates(new_date, rate, repeat_until)[1:]
        add_occurrences(model, row.id, later_dates, **copied_fields(row),
                        reoccuring_rate=rate, repeat_until=repeat_until)

def apply_edit(model, row, form):
    """Shared by todo and event edits. A one-off is simply updated (or turned
    into a series if a repeat rate was picked). For a recurring item, scope
    'one' changes only this occurrence; scope 'all' changes every occurrence.
    A changed repeat rule re-plans the series from this occurrence on."""
    title = form['title']
    description = form['description']
    new_date = parse_form_date(form['date'])
    new_time = parse_form_time(form['time'])
    rate = (normalize_reoccuring_rate(form['reoccuring_rate'])
            if 'reoccuring_rate' in form else (row.reoccuring_rate or None))
    repeat_until = parse_form_date(form['repeat_until']) if 'repeat_until' in form else row.repeat_until
    if new_date is None or rate is None:
        # Only a dated item can repeat.
        rate, repeat_until = None, None
    scope = form.get('scope', 'one')

    # Older rows store "no repeat" as '' rather than NULL.
    old_rate = row.reoccuring_rate or None
    is_series = old_rate is not None
    schedule_changed = rate != old_rate or (rate is not None and repeat_until != row.repeat_until)

    # Only events have a length.
    length = {'extra_days': parse_extra_days(form, new_date)} if model is Event and 'end_date' in form else {}
    def set_length(r):
        for name, value in length.items():
            setattr(r, name, value)

    # Repeat-rule changes always go to the whole series, whichever button was pressed.
    if is_series and scope == 'one' and not schedule_changed:
        row.title, row.description, row.date, row.time = title, description, new_date, new_time
        set_length(row)
    elif is_series or schedule_changed:
        rows = series_rows(model, row)
        for r in rows:
            r.title, r.description, r.time = title, description, new_time
            set_length(r)
        if schedule_changed:
            reschedule(model, row, new_date, rate, repeat_until)
        elif new_date != row.date:
            shift = new_date - row.date
            for r in rows:
                r.date += shift
    else:
        row.title, row.description, row.date, row.time = title, description, new_date, new_time
        set_length(row)

    todo.session.commit()

def todo_payload(t):
    """What the shared todo dialogs need to show and edit one todo."""
    rate = t.reoccuring_rate or ''
    when = ''
    if t.date:
        when = nice_date(t.date) + (f' · {nice_time(t.time)}' if t.time else '')
    return {
        'title': t.title,
        'description': t.description,
        'date': t.date.strftime('%Y-%m-%d') if t.date else '',
        'time': t.time.strftime('%H:%M') if t.time else '',
        'when': when,
        'overdue': bool(t.date and t.date.date() < local_today()),
        'rate': rate,
        'repeat_until': t.repeat_until.strftime('%Y-%m-%d') if t.repeat_until else '',
        'toggle_url': url_for('toggle', event_id=t.id),
        'edit_url': url_for('edit', event_id=t.id),
        'delete_url': url_for('delete', event_id=t.id),
        'delete_series_url': url_for('delete_todo_series', series_id=t.series_id) if rate and t.series_id else '',
    }

@app.route('/')
def index():
    top_up_open_series()
    today = local_today()

    # ?date=YYYY-MM-DD centres the calendar on that date ("Go to date"),
    # so events further out than the usual window can be reached.
    try:
        focus_date = datetime.date.fromisoformat(request.args.get('date', ''))
    except ValueError:
        focus_date = None

    todos_by_date = build_todos_by_date()
    no_deadlines = Todo.query.filter(Todo.date == None, Todo.done == False).all()
    deadlines = filter_to_next_occurrence(open_dated_todos())

    # Set by toggle() right after a todo is checked off, so the page can offer Undo.
    undo_id = request.args.get('undo', type=int)
    undo_todo = todo.session.get(Todo, undo_id) if undo_id else None
    if undo_todo is not None and not undo_todo.done:
        undo_todo = None

    shown_todos = no_deadlines + deadlines + [t for day in todos_by_date.values() for t in day]
    todo_data = {t.id: todo_payload(t) for t in shown_todos}

    return render_template('index.html', no_deadlines=no_deadlines, deadlines=deadlines,
                            undo_todo=undo_todo, todo_data=todo_data,
                            rows=build_calendar_rows(build_weeks_around(focus_date or today)), today=today, focus_date=focus_date,
                            todos_by_date=todos_by_date)

@app.get('/calendar/weeks')
def calendar_weeks():
    """More week rows, as HTML, for the calendar's endless scrolling."""
    try:
        start = datetime.date.fromisoformat(request.args.get('start', ''))
        count = min(max(int(request.args.get('count', '')), 1), MAX_WEEKS_PER_REQUEST)
        weeks = build_weeks(start, count)
    except (ValueError, OverflowError):
        abort(400)
    return render_template('calendar_weeks.html', rows=build_calendar_rows(weeks), today=local_today(), focus_date=None,
                            todos_by_date=build_todos_by_date())

SEARCH_LIMIT = 50

@app.get('/search')
def search():
    """Events and open todos whose title or description has every word typed.
    A repeating item is listed once, at its next occurrence (or its last, if
    it's over). Upcoming first, then undated todos, then past, newest first."""
    words = request.args.get('q', '').casefold().split()
    if not words:
        return jsonify(results=[])
    today = local_today()

    def matches(item):
        haystack = f'{item.title} {item.description}'.casefold()
        return all(word in haystack for word in words)

    upcoming, past = [], []
    undated = [t for t in Todo.query.filter(Todo.date == None, Todo.done == False).all() if matches(t)]
    for item in filter(matches, open_dated_todos() + Event.query.all()):
        last_day = item.last_day if isinstance(item, Event) else item.date.date()
        (upcoming if last_day >= today else past).append(item)
    upcoming.sort(key=lambda item: (item.date, calendar_day_sort_key(item)))
    past.sort(key=lambda item: (item.date, calendar_day_sort_key(item)), reverse=True)

    results, seen_series = [], set()
    for item in upcoming + undated + past:
        kind = 'event' if isinstance(item, Event) else 'todo'
        if item.reoccuring_rate and item.series_id is not None:
            if (kind, item.series_id) in seen_series:
                continue
            seen_series.add((kind, item.series_id))
        when = nice_date(item.date) if item.date else 'No date'
        if kind == 'event' and item.extra_days:
            when += f' – {nice_date(item.last_day)}'
        if item.time:
            when += f' · {nice_time(item.time)}'
        if item.reoccuring_rate:
            when += f' · repeats {item.reoccuring_rate}'
        results.append({'kind': kind, 'id': item.id, 'title': item.title, 'when': when,
                        'date': item.date.date().isoformat() if item.date else ''})
    return jsonify(results=results[:SEARCH_LIMIT])

@app.post('/create/')
def create():
    title = request.form['title']
    description = request.form['description']
    date = parse_form_date(request.form['date'])
    time = parse_form_time(request.form['time'])
    reoccuring_rate = normalize_reoccuring_rate(request.form['reoccuring_rate'])
    repeat_until = parse_form_date(request.form.get('repeat_until'))

    if reoccuring_rate and date:
        occurrence_dates = generate_recurrence_dates(date, reoccuring_rate, repeat_until)
    else:
        reoccuring_rate, repeat_until = None, None
        occurrence_dates = [date]

    create_series(Todo, occurrence_dates, title=title, description=description,
                    time=time, reoccuring_rate=reoccuring_rate, repeat_until=repeat_until)

    return back_to_page()

@app.post('/<int:event_id>/edit/')
def edit(event_id):
    event = Todo.query.get_or_404(event_id)
    apply_edit(Todo, event, request.form)
    return back_to_page()

@app.post('/<int:event_id>/delete/')
def delete(event_id):
    event = Todo.query.get_or_404(event_id)
    todo.session.delete(event)
    todo.session.commit()
    return back_to_page()

@app.post('/series/<int:series_id>/delete/')
def delete_todo_series(series_id):
    Todo.query.filter_by(series_id=series_id).delete()
    todo.session.commit()
    return back_to_page()

@app.post('/<int:event_id>/toggle/')
def toggle(event_id):
    event = Todo.query.get_or_404(event_id)
    event.done = not event.done
    todo.session.commit()
    if event.done:
        return back_to_page(undo=event.id)
    return back_to_page()

@app.post('/events/create/')
def create_event():
    title = request.form['title']
    description = request.form['description']
    date = parse_form_date(request.form['date'])
    time = parse_form_time(request.form['time'])
    reoccuring_rate = normalize_reoccuring_rate(request.form.get('reoccuring_rate', 'none'))
    repeat_until = parse_form_date(request.form.get('repeat_until'))

    if reoccuring_rate:
        occurrence_dates = generate_recurrence_dates(date, reoccuring_rate, repeat_until)
    else:
        repeat_until = None
        occurrence_dates = [date]

    create_series(Event, occurrence_dates, title=title, description=description,
                    time=time, extra_days=parse_extra_days(request.form, date),
                    reoccuring_rate=reoccuring_rate, repeat_until=repeat_until)

    return back_to_page()

@app.post('/events/<int:event_id>/edit/')
def edit_event(event_id):
    event = Event.query.get_or_404(event_id)
    apply_edit(Event, event, request.form)
    return back_to_page()

@app.post('/events/<int:event_id>/delete/')
def delete_event(event_id):
    event = Event.query.get_or_404(event_id)
    todo.session.delete(event)
    todo.session.commit()
    return back_to_page()

@app.post('/events/series/<int:series_id>/delete/')
def delete_event_series(series_id):
    Event.query.filter_by(series_id=series_id).delete()
    todo.session.commit()
    return back_to_page()

if __name__ == '__main__':
    app.run()
