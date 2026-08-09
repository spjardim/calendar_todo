import os
import datetime
from flask import Flask, render_template, request, url_for, redirect, jsonify
from flask_sqlalchemy import SQLAlchemy

from sqlalchemy.sql import func


basedir = os.path.abspath(os.path.dirname(__file__))

db_path = os.environ.get('DATABASE_PATH', os.path.join(basedir, 'database.db'))
os.makedirs(os.path.dirname(db_path), exist_ok=True)

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = f'sqlite:///{db_path}'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

todo = SQLAlchemy(app)


class Todo(todo.Model):
    id = todo.Column(todo.Integer, primary_key=True)
    title = todo.Column(todo.String(100), nullable=False)
    description = todo.Column(todo.String(100), nullable=False)

    date = todo.Column(todo.DateTime(timezone=True), nullable=True)
    time = todo.Column(todo.Time, nullable=True)

    reoccuring_rate = todo.Column(todo.String(100), nullable=True)

    done = todo.Column(todo.Boolean, default=False, nullable=False)

    series_id = todo.Column(todo.Integer, nullable=True)

    # bio = todo.Column(todo.Text)

    def __repr__(self):
        return f'<ID: {self.id} Title: {self.title} Description: {self.description} Date: {self.date} Time: {self.time} Reoccuring_Rate: {self.reoccuring_rate}>'

    def __eq__(self, other):
        return self.id == other.id

    def __ne__(self, other):
        return self.id != other.id
    
    def __lt__(self, other):
        if self.date != other.date:
            return self.date < other.date

        if self.time is None and other.time is None:
            return self.id < other.id

        if self.time is None:
            return False

        if other.time is None:
            return True

        if self.time != other.time:
            return self.time < other.time

        return self.id < other.id
    
    def __le__(self, other):
        return self < other or self == other

    def __gt__(self, other):
        if self.date != other.date:
            return self.date > other.date

        if self.time is None and other.time is None:
            return self.id > other.id

        if self.time is None:
            return False

        if other.time is None:
            return True

        if self.time != other.time:
            return self.time > other.time

        return self.id > other.id

    def __ge__(self, other):
        return self > other or self == other


class Event(todo.Model):
    id = todo.Column(todo.Integer, primary_key=True)
    title = todo.Column(todo.String(100), nullable=False)
    description = todo.Column(todo.String(100), nullable=False)

    date = todo.Column(todo.DateTime(timezone=True), nullable=False)
    time = todo.Column(todo.Time, nullable=True)

    reoccuring_rate = todo.Column(todo.String(100), nullable=True)

    series_id = todo.Column(todo.Integer, nullable=True)

    def __repr__(self):
        return f'<Event {self.id} {self.title} {self.date} {self.time}>'


with app.app_context():
    todo.create_all()

data_version = 0

@app.after_request
def bump_data_version(response):
    global data_version
    if request.method == 'POST' and response.status_code < 400:
        data_version += 1
    return response

@app.context_processor
def inject_data_version():
    return {'data_version': data_version}

@app.get('/api/version')
def api_version():
    return jsonify(version=data_version)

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

def build_weeks():
    weeks = []
    for i in range(-4 * 7, 4 * 7 + 1):
        week_start = get_start_of_week(datetime.datetime.today().date()) + datetime.timedelta(weeks=i)
        weeks.append([day for day in (week_start + datetime.timedelta(days=d) for d in range(7))])
    return weeks

def build_todos_by_date():
    todos_by_date = {}
    for t in Todo.query.filter(Todo.date != None, Todo.done == False).all():
        todos_by_date.setdefault(t.date.date(), []).append(t)
    return todos_by_date

def build_events_by_date():
    events_by_date = {}
    for e in Event.query.all():
        events_by_date.setdefault(e.date.date(), []).append(e)
    return events_by_date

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

def generate_recurrence_dates(start_date, interval, repeat_until):
    """Model-agnostic: given a start date, an interval, and an end date, return
    every occurrence from start_date through repeat_until (inclusive). Used by
    both Todo and Event creation."""
    if repeat_until is None:
        return [start_date]

    if interval == 'monthly':
        dates = [start_date]
        i = 1
        while True:
            next_date = add_months(start_date, i)
            if next_date > repeat_until:
                return dates
            dates.append(next_date)
            i += 1

    step_by_interval = {
        'daily': datetime.timedelta(days=1),
        'weekly': datetime.timedelta(weeks=1),
        'bi-weekly': datetime.timedelta(weeks=2),
    }
    step = step_by_interval.get(interval)
    if step is None:
        return [start_date]

    dates = [start_date]
    next_date = start_date + step
    while next_date <= repeat_until:
        dates.append(next_date)
        next_date += step
    return dates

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

def filter_to_next_occurrence(todos):
    """Todos already sorted soonest-first. Non-recurring todos always show;
    for a recurring series, only the earliest not-done occurrence shows."""
    result = []
    seen_series = set()
    for t in todos:
        if t.series_id is None:
            result.append(t)
        elif t.series_id not in seen_series:
            result.append(t)
            seen_series.add(t.series_id)
    return result

@app.route('/')
def index():
    no_deadlines = Todo.query.filter(Todo.date == None, Todo.done == False).all()
    deadlines = Todo.query.filter(Todo.date != None, Todo.done == False).all()
    deadlines.sort()
    deadlines = filter_to_next_occurrence(deadlines)
    return render_template('index.html', no_deadlines=no_deadlines, deadlines=deadlines,
                            weeks=build_weeks(), today=datetime.datetime.today().date(),
                            todos_by_date=build_todos_by_date(), events_by_date=build_events_by_date())

@app.route('/calendar/')
def calendar():
    return render_template('calendar_page.html', weeks=build_weeks(), today=datetime.datetime.today().date(),
                            todos_by_date=build_todos_by_date(), events_by_date=build_events_by_date())

@app.route('/<int:event_id>/')
def detail(event_id):
    event = Todo.query.get_or_404(event_id)
    return render_template('detail.html', event=event)

@app.route('/create/', methods=('GET', 'POST'))
def create():
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        date_str = request.form['date']
        time_str = request.form['time']
        reoccuring_rate = normalize_reoccuring_rate(request.form['reoccuring_rate'])
        repeat_until_str = request.form.get('repeat_until')

        date = datetime.datetime.strptime(date_str, '%Y-%m-%d') if date_str else None
        time = datetime.datetime.strptime(time_str, '%H:%M').time() if time_str else None
        repeat_until = datetime.datetime.strptime(repeat_until_str, '%Y-%m-%d') if repeat_until_str else None

        if reoccuring_rate and date:
            occurrence_dates = generate_recurrence_dates(date, reoccuring_rate, repeat_until)
        else:
            occurrence_dates = [date]

        create_series(Todo, occurrence_dates, title=title, description=description,
                        time=time, reoccuring_rate=reoccuring_rate)

        return redirect(url_for('index'))

    return render_template('create.html')

@app.route('/<int:event_id>/edit/', methods=('GET', 'POST'))
def edit(event_id):
    event = Todo.query.get_or_404(event_id)

    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        date_str = request.form['date']
        time_str = request.form['time']
        reoccuring_rate = normalize_reoccuring_rate(request.form['reoccuring_rate'])

        event.title = title
        event.description = description
        event.date = datetime.datetime.strptime(date_str, '%Y-%m-%d') if date_str else None
        event.time = datetime.datetime.strptime(time_str, '%H:%M').time() if time_str else None
        event.reoccuring_rate = reoccuring_rate

        todo.session.add(event)
        todo.session.commit()

        return redirect(url_for('index'))

    return render_template('edit.html', event=event)

@app.post('/<int:event_id>/delete/')
def delete(event_id):
    event = Todo.query.get_or_404(event_id)
    todo.session.delete(event)
    todo.session.commit()
    return redirect(url_for('index'))

@app.post('/series/<int:series_id>/delete/')
def delete_todo_series(series_id):
    Todo.query.filter_by(series_id=series_id).delete()
    todo.session.commit()
    return redirect(url_for('index'))

@app.post('/<int:event_id>/toggle/')
def toggle(event_id):
    event = Todo.query.get_or_404(event_id)
    event.done = not event.done
    todo.session.commit()
    return redirect(url_for('index'))

@app.post('/events/create/')
def create_event():
    title = request.form['title']
    description = request.form['description']
    date = datetime.datetime.strptime(request.form['date'], '%Y-%m-%d')
    time_str = request.form['time']
    time = datetime.datetime.strptime(time_str, '%H:%M').time() if time_str else None
    reoccuring_rate = normalize_reoccuring_rate(request.form.get('reoccuring_rate', 'none'))
    repeat_until_str = request.form.get('repeat_until')
    repeat_until = datetime.datetime.strptime(repeat_until_str, '%Y-%m-%d') if repeat_until_str else None

    if reoccuring_rate:
        occurrence_dates = generate_recurrence_dates(date, reoccuring_rate, repeat_until)
    else:
        occurrence_dates = [date]

    create_series(Event, occurrence_dates, title=title, description=description,
                    time=time, reoccuring_rate=reoccuring_rate)

    return redirect(url_for('index'))

@app.post('/events/<int:event_id>/edit/')
def edit_event(event_id):
    event = Event.query.get_or_404(event_id)

    event.title = request.form['title']
    event.description = request.form['description']
    event.date = datetime.datetime.strptime(request.form['date'], '%Y-%m-%d')
    time_str = request.form['time']
    event.time = datetime.datetime.strptime(time_str, '%H:%M').time() if time_str else None

    todo.session.commit()

    return redirect(url_for('index'))

@app.post('/events/<int:event_id>/delete/')
def delete_event(event_id):
    event = Event.query.get_or_404(event_id)
    todo.session.delete(event)
    todo.session.commit()
    return redirect(url_for('index'))

@app.post('/events/series/<int:series_id>/delete/')
def delete_event_series(series_id):
    Event.query.filter_by(series_id=series_id).delete()
    todo.session.commit()
    return redirect(url_for('index'))

if __name__ == '__main__':
    app.run()