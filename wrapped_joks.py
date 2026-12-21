"""Witty English comments for Frigo Wrapped. Pure string logic, no I/O.
Each pool is picked deterministically (seeded on player+year+key) so regenerating
the file does not reshuffle the jokes."""
import random


def pick(pool, seed):
    return random.Random(seed).choice(pool)


GRINDER = [
    "Thank you for being such a vital part of the frigo society. You should get a hobby though. Or a job, maybe?",
    "The frigo servers send their regards. Your family keeps wondering why your toilet breaks last so long.",
    "You're not playing frigo, frigo is playing you. Touch grass. Preferably Grassy Terrain.",
]
GHOST = [
    "Pretending to be busy doing something else because you're cool, ah?",
    "Your membership is hanged by its pinky finger through some mild gym stuff interest. Play some F.",
    "Ah yes, work-family-vgc, 'a life'. Sure. Why are you still in the group?",
]
REGULAR = [
    "Steady as a Shuckle. Never too much, never too little, never any fun at parties.",
    "A perfectly average frigante. The beige of the frigo society.",
    "Consistent. Reliable. Boring. The three pillars of your frigo career.",
]
CASUAL = [
    "You show up when you feel like it. A true frigo tourist.",
    "Frigo is your side quest and you're not halfway through it.",
    "I guess you're in the group to pretend you're into gym stuff."
]

WINCON_MANY = [
    "You basically never met a Pokémon you didn't want to bet your life on.",
    "As long as it breathes, it's a wincon for you.",
    "Variety is the spice of life. Make it your whole trait if that makes you feel better.",
]
WINCON_FEW = [
    "You found a comfort Pokémon and you're not letting go. Respect. Or concern?",
    "We get it, you don't want to look edgy. Unless?",
    "Your wincon list fits on a post-it. Creativity just isn't your thing.",
]
WINCON_MID = [
    "A healthy mix of 'I have a plan' and 'I hope I can be ignored'.",
    "Sometimes you wake up Tel Aviv, others you feel like trying Spidops (surely you're not Spite).",
    "A little bit of Lugia and a little bit of Flamigo, with a sprinkle of randomness."
    ]

FAIL_INTRO = [
    "You believed in these. They did not believe in you.",
    "Your personal graveyard. Press F to pay respects (won't trigger a request for a Frigo this time).",
]

STOLEN_NONE = [
    "Nobody stole anything from you. You probably never owned anything worth stealing.",
]
STOLEN_SOME = [
    "Thieves walk among us. Some of them have your Pokémon.",
    "Your unicums, now in somebody else's trophy case. Sleep tight.",
]
THIEF_ALSO = [
    "And you? You're no saint, you stole from others too.",
    "You definitely picked other players' pockets too."
]

SVERG_NONE = [
    "Not a single virgin Pokémon was deflowered by you. Feeling like that makes Tel Aviv Happy?",
    "Not one sverginata in the whole year. Some people make history. You make the background noise.",
    "Seriously? Not even one cesso? Lowkirk more edgy than anything else.",
]
SVERG_ONE = ["Just one. Make it count. You didn't."]
SVERG_MANY = [
    "A true Pokémon deflowerer. Society is concerned.",
    "You can smell a virgin even before typing /showteam in the chat. Damn dude.",
    "You definitely tried to make a name for yourself among the sverginators."
    ]

CHINOTTO_HIGH = [
    "Chinotto in its purest form: you almost smell like mandarines.",
    "Your wincons definitely baffle the other players every time. You do you.",
]
CHINOTTO_LOW = [
    "Do you sleep with a Netanyahu plush or something? Geez.",
    "Tragically mainstream. Trying to impress Tel Aviv as a daily endeavor.",
]
CHINOTTO_MID = [
    "Mildly eccentric. Midstream with a slight tad of cessi.",
    "You're no Israel nor Saint Kitts and Nevis, make up your mind bro."
    ]

WINRATE_HIGH = ["You win quite a lot. Don't pretend like it's something.",
                "Top of the winrate food chain. Want a pat pat on the back?"]
WINRATE_LOW = ["Damn, competing with defava for the lowest winrates uh?",
               "Your winrate is a cry for help. Participation trophy incoming."]
WINRATE_MID = [
    "You win some, you lose some. Mostly you complain either way.",
    "Mid winrate, probably going for volume."
    ]

SVERG_FEW = ["A couple of virgin mons fell for you. Don't let it go to your head."]
SVERG_TOP = [
    "One of the group's designated deflowerer. Cessi lock their doors when you log in.",
    "Hope you find meaning in something else other than sverginating cessi."
    ]

FAIL_NONE = ["Not a single wincon failed. Liar, or you never bet on anything."]
FAIL_ZERO = [
    "Man, you really tried with {mon} uh? 0/{n}. Just give up.",
    "{mon}, {n} times, never once a win. Is it love or is it denial?",
    "0/{n} with {mon}. It's not a wincon, it's a cry for help.",
]
FAIL_ZERO_BIG = [
    "lol {mon}? {n} times? Zero wins. Basically autowin for the others.",
    "0/{n} with {mon}. At this point it's not bad luck, it's a lifestyle.",
    "{n} attempts with {mon} and not a single win. Bleeding won't stop.",
]
FAIL_MANY = [""]

STOLEN_MANY = ["Robbed blind. Your unicums are basically public property."]

SOULMATE_HIGH = [
    "Two peas in a Love Ball.",
    "Soulmates like Fato and Spite flirting.",
    "I mean, get a room you guys.",
]
SOULMATE_MID = [
    "Like two cousins who'd sit together at a wedding.",
    "A decent match. Same vibes, different level of shame.",
]
SOULMATE_LOW = [
    "Nobody here is really like you. Your closest match is a polite coincidence.",
    "You're a unique snowflake. Or just an outlier. Probably both and you're bad.",
]
SOULMATE = SOULMATE_HIGH
