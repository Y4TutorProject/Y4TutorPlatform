from enum import Enum

class LearningTeachingStyles(Enum):
    AUDITORY = "auditory"
    VISUAL = "visual"
    READING_WRITING = "reading_writing"
    KINESTHETIC = "kinesthetic"

class Time(Enum):
    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    FLEXIBLE = "flexible"

class Location(Enum):
    ONLINE = "online"
    IN_PERSON = "in_person"
    FLEXIBLE = "flexible"