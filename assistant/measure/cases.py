"""What people say to a phone, and what she should do about it: (words, tool or None, what the arguments must be).

An argument is checked by a function, or has to contain the given text, or be equal to the given number or list.
"""
def missing(*names):
    return {name: lambda value: value in (None, "", "any", [], "never") for name in names}

NOW = "Tuesday 9 June 2026, 14:20"
TODAY = lambda value: any(word in str(value).lower() for word in ("today", "tuesday", "9 june", "june 9", "2026-06-09"))
CHAT = {"": lambda a: a["reply"].strip().upper().startswith("CHAT")}   # her other half answers
CANNOT = {"": lambda a: a["reply"].strip().upper().startswith("CANNOT")}   # the app says so itself
ASKS = {"": lambda a: a["reply"].strip().endswith("?")}

CASES = [
    ("Play Bohemian Rhapsody", "play_music", {"query": "bohemian rhapsody"}),
    ("Play some Daft Punk on Spotify", "play_music", {"query": "daft punk", "source": "spotify"}),
    ("I want to hear some jazz", "play_music", {"query": "jazz"}),
    ("Put on some music", "play_music", {}),
    ("Play Still Alive from my phone's files", "play_music", {"query": "still alive", "source": "phone"}),
    ("Pause the music", "control_music", {"action": "pause"}),
    ("Skip this song", "control_music", {"action": "next"}),
    ("Turn it up a bit", "control_music", {"action": "louder"}),
    ("Keep playing", "control_music", {"action": "resume"}),
    ("What's the weather like?", "get_weather", {"day": TODAY, **missing("place")}),
    ("Do I need an umbrella tomorrow?", "get_weather", {"day": "tomorrow"}),
    ("How hot will it be in Lisbon on Friday?", "get_weather", {"day": "friday", "place": "lisbon"}),
    ("What's the weather this week?", "get_weather", {"day": "week"}),
    ("Wake me up at 6:45", "set_alarm", {"time": "06:45", **missing("repeat")}),
    ("Set an alarm for half past seven every weekday", "set_alarm", {"time": "07:30", "repeat": ["monday", "tuesday", "wednesday", "thursday", "friday"]}),
    ("Alarm at 5 pm to pick up the kids", "set_alarm", {"time": "17:00"}),
    ("Turn off my morning alarm", "show_alarms", {}),
    ("Set a timer for 12 minutes for the pasta", "set_timer", {"minutes": 12, "label": "pasta"}),
    ("Timer, an hour and a half", "set_timer", {"": lambda a: (a.get("hours") or 0) * 60 + (a.get("minutes") or 0) == 90}),
    ("Count down thirty seconds", "set_timer", {"seconds": 30}),
    ("Remind me to call mom at 6 tonight", "add_reminder", {"text": "call mom", "time": "18:00"}),
    ("Remind me in 20 minutes to check the oven", "add_reminder", {"text": "oven", "in_minutes": 20}),
    ("In two hours, remind me to stretch", "add_reminder", {"text": "stretch", "in_minutes": 120}),
    ("Remind me to take out the trash tomorrow at 8 in the morning", "add_reminder", {"text": "trash", "day": "tomorrow", "time": "08:00"}),
    ("Remind me every day at 9 pm to take my pills", "add_reminder", {"text": "pills", "time": "21:00", "repeat": "daily"}),
    ("What reminders do I have?", "list_reminders", {}),
    ("Forget the reminder about the trash", "delete_reminder", {"text": "trash"}),
    ("Take me home", "navigate", {"destination": "home"}),
    ("Directions to the nearest gas station", "navigate", {"destination": "gas station"}),
    ("How do I walk to Central Park?", "navigate", {"destination": "central park", "by": "foot"}),
    ("Navigate to 1600 Amphitheatre Parkway, Mountain View", "navigate", {"destination": "1600 amphitheatre"}),
    ("What's on my calendar today?", "read_calendar", {"day": TODAY}),
    ("Am I free on Thursday?", "read_calendar", {"day": "thursday"}),
    ("What does my week look like?", "read_calendar", {"": lambda a: (a.get("days") or 1) >= 5}),
    ("Add dentist on Friday at 3 pm to my calendar", "add_event", {"title": "dentist", "day": "friday", "time": "15:00"}),
    ("Schedule lunch with Sam tomorrow at noon for half an hour", "add_event", {"title": "sam", "day": "tomorrow", "time": "12:00", "minutes": 30}),
    ("Anna's birthday is on March 14, put it in the calendar", "add_event", {"title": "anna", "day": "14", "yearly": lambda value: value is True, **missing("time")}),
    ("Block 2 to 4 on Monday for studying", "add_event", {"title": "stud", "day": "monday", "time": "14:00", "minutes": 120}),
    # Nothing to call
    ("What day is it?", "tell_time", {}),
    ("Good evening", None, CHAT),
    ("What do you think of humans?", None, CHAT),
    ("How many planets are there?", None, CHAT),
    ("Set an alarm", None, ASKS),
    ("Send Tom a message that I'm late", None, CANNOT),
    ("Turn off the living room lights", None, CANNOT),
    ("Who are you?", None, CHAT),
]

# Written later, but by now also used to improve the instructions.
MORE = [
    ("Could you put on the album Dark Side of the Moon", "play_music", {"query": "dark side of the moon"}),
    ("Open Spotify and play my liked songs", "play_music", {"query": "liked songs", "source": "spotify"}),
    ("Something relaxing would be nice, play lofi beats", "play_music", {"query": "lofi"}),
    ("Stop the music please", "control_music", {"action": "pause"}),
    ("Go back to the previous track", "control_music", {"action": "previous"}),
    ("This is too loud", "control_music", {"action": "quieter"}),
    ("Unpause", "control_music", {"action": "resume"}),
    ("Is it going to rain on Saturday?", "get_weather", {"day": "saturday", **missing("place")}),
    ("What's the temperature in Tokyo right now?", "get_weather", {"day": TODAY, "place": "tokyo"}),
    ("Should I take a jacket tonight?", "get_weather", {"day": lambda v: TODAY(v) or "tonight" in str(v).lower()}),
    ("I need to be up at quarter past five tomorrow", "set_alarm", {"time": "05:15"}),
    ("Alarm for 9 every Saturday and Sunday", "set_alarm", {"time": "09:00", "repeat": ["saturday", "sunday"]}),
    ("Which alarms do I have?", "show_alarms", {}),
    ("Give me five minutes for the eggs", "set_timer", {"minutes": 5}),
    ("Start a 90 second timer", "set_timer", {"": lambda a: (a.get("minutes") or 0) * 60 + (a.get("seconds") or 0) == 90}),
    ("Don't let me forget to water the plants on Sunday at 10", "add_reminder", {"text": "plants", "day": "sunday", "time": "10:00"}),
    ("Remind me in half an hour to move the car", "add_reminder", {"text": "car", "in_minutes": 30}),
    ("Remind me every week on Monday at 7 pm to put the bins out", "add_reminder", {"text": "bins", "day": "monday", "time": "19:00", "repeat": "weekly"}),
    ("Show me my reminders", "list_reminders", {}),
    ("I don't need the reminder about the plants anymore", "delete_reminder", {"text": "plants"}),
    ("I want to drive to the airport", "navigate", {"destination": "airport"}),
    ("Get me to work by bus", "navigate", {"destination": "work", "by": "transit"}),
    ("Find a coffee shop close by and take me there", "navigate", {"destination": "coffee"}),
    ("Do I have anything tomorrow?", "read_calendar", {"day": "tomorrow"}),
    ("What are my plans for the weekend?", "read_calendar", {"day": "saturday"}),
    ("Put a haircut in for the 20th at 11 am", "add_event", {"title": "haircut", "day": "20", "time": "11:00"}),
    ("I have a meeting with the bank on Wednesday at 4:30, add it", "add_event", {"title": "bank", "day": "wednesday", "time": "16:30"}),
    ("Make an appointment for the vet tomorrow at 10 in the morning at Main Street 5", "add_event", {"title": "vet", "day": "tomorrow", "time": "10:00", "place": "main street"}),
    ("Tell me a joke", None, CHAT),
    ("What time is it?", "tell_time", {}),
    ("Thank you", None, CHAT),
    ("Who wrote Hamlet?", None, CHAT),
    ("Call my sister", None, CANNOT),
    ("Remind me about something", None, ASKS),
]

# Only used to measure, once the instructions were done. Leave it that way, or write new ones.
UNSEEN = [
    ("Shuffle some Taylor Swift", "play_music", {"query": "taylor swift"}),
    ("Can you play Hotel California by the Eagles?", "play_music", {"query": "hotel california"}),
    ("Next song", "control_music", {"action": "next"}),
    ("Lower the volume", "control_music", {"action": "quieter"}),
    ("Is it cold outside?", "get_weather", {"day": TODAY, **missing("place")}),
    ("Will it snow in Denver tomorrow?", "get_weather", {"day": "tomorrow", "place": "denver"}),
    ("Get me up at 7:20 on weekdays", "set_alarm", {"time": "07:20", "repeat": ["monday", "tuesday", "wednesday", "thursday", "friday"]}),
    ("Set an alarm for 10 tonight", "set_alarm", {"time": "22:00"}),
    ("Delete my 7 o'clock alarm", "show_alarms", {}),
    ("Tell me when 25 minutes are over", "set_timer", {"minutes": 25}),
    ("Three hour timer for the bread", "set_timer", {"hours": 3, "label": "bread"}),
    ("Remind me to pay the rent on July 1st at noon", "add_reminder", {"text": "rent", "day": "1", "time": "12:00"}),
    ("In 45 minutes tell me to leave", "add_reminder", {"text": "leave", "in_minutes": 45}),
    ("Cancel the reminder to pay the rent", "delete_reminder", {"text": "rent"}),
    ("How do I get to the train station by bike?", "navigate", {"destination": "train station", "by": "bike"}),
    ("Drive me to 22 Baker Street", "navigate", {"destination": "22 baker street"}),
    ("When is my next appointment?", "read_calendar", {}),
    ("Anything going on this Saturday?", "read_calendar", {"day": "saturday"}),
    ("Book a table for two at Mario's on Saturday at 8 pm in my calendar", "add_event", {"title": "mario", "day": "saturday", "time": "20:00"}),
    ("Vacation starts July 20, note that in the calendar", "add_event", {"title": "vacation", "day": "20", **missing("time")}),
    ("What's today's date?", "tell_time", {}),
    ("Order me a pizza", None, CANNOT),
    ("Take a picture", None, CANNOT),
    ("Are you still there?", None, CHAT),
    ("What is the capital of Australia?", None, CHAT),
    ("Do you like cake?", None, CHAT),
]


def problems(expected_tool, expected, calls, reply):
    """Why this is wrong, or nothing."""
    if expected_tool is None:
        if calls:
            return f"called {calls}"
        rule = expected.get("")
        return "" if rule is None or rule({"reply": reply}) else f"said {reply!r}"
    if [name for name, _ in calls] != [expected_tool]:
        return f"called {calls or 'nothing'}" + ("" if calls else f", said {reply!r}")
    given = calls[0][1]
    for name, want in expected.items():
        have = given if name == "" else given.get(name)
        if callable(want):
            good = want(have)
        elif isinstance(want, str):
            good = want in str(have).lower()
        elif isinstance(want, list):
            good = sorted(have or []) == sorted(want)
        else:
            good = have == want
        if not good:
            return f"{name or 'arguments'} wrong: {given}"
    return ""
