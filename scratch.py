from app import app, todo, Todo

# with app.app_context():
#     no_deadline = Todo.query.filter(Todo.date == None).all()
#     deadline = Todo.query.filter(Todo.date != None).all()
#     deadline.sort()
#     for dead in deadline:
#         print(dead.date.date())

from datetime import datetime, timedelta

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
    start_of_week = date - timedelta(days=weekday)
    return start_of_week

print(get_weekday(datetime.today().date())) 
print(get_start_of_week(datetime.today().date())) 
print(get_start_of_week(datetime.today().date() - timedelta(days=7*4)))  # Of getting back scrolling boundary of 4 weeks ago
print(get_start_of_week(datetime.today().date() + timedelta(days=7*4)))  # Of getting back scrolling boundary of 8 weeks ago
print(datetime.today().strftime("%b"))  # Of getting back scrolling boundary of 8 weeks ago
print(datetime.month)
# weeks = []

# for i in range(-4, 5):
#     week_start = get_start_of_week(datetime.today().date()) + timedelta(weeks=i)
#     weeks.append([day for day in (week_start + timedelta(days=d) for d in range(7))])

# print(weeks)
