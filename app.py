import os
import datetime
from flask import Flask, render_template, request, url_for, redirect
from flask_sqlalchemy import SQLAlchemy

from sqlalchemy.sql import func


basedir = os.path.abspath(os.path.dirname(__file__))

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] =\
        'sqlite:///' + os.path.join(basedir, 'database.db')
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

todo = SQLAlchemy(app)


class Todo(todo.Model):
    id = todo.Column(todo.Integer, primary_key=True)
    title = todo.Column(todo.String(100), nullable=False)
    description = todo.Column(todo.String(100), nullable=False)

    date = todo.Column(todo.DateTime(timezone=True), nullable=True)
    time = todo.Column(todo.Time, nullable=True)

    reoccuring = todo.Column(todo.DateTime(timezone=True), nullable=True)
    reoccuring_rate = todo.Column(todo.String(100), nullable=True)

    # bio = todo.Column(todo.Text)

    def __repr__(self):
        return f'<Todo {self.title}>'

with app.app_context():
    todo.create_all()

@app.route('/')
def index():
    event = Todo.query.all()
    return render_template('index.html', events=event)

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
        reoccuring_rate = request.form['reoccuring_rate']

        date = datetime.datetime.strptime(date_str, '%Y-%m-%d') if date_str else None
        time = datetime.datetime.strptime(time_str, '%H:%M').time() if time_str else None

        new_todo = Todo(title=title,
                          description=description,
                          date=date,
                          time=time,
                          reoccuring_rate=reoccuring_rate)
        todo.session.add(new_todo)
        todo.session.commit()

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
        reoccuring_rate = request.form['reoccuring_rate']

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
