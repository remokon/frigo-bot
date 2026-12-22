"""Witty English comments for Frigo Wrapped. Pure string logic, no I/O.
Each pool is picked deterministically (seeded on player+year+key) so regenerating
the file does not reshuffle the jokes."""
import random


def pick(pool, seed):
    return random.Random(seed).choice(pool)


GRINDER = [
    "Thank you for being such a vital part of the frigo society. You should get a hobby though. Or a job, maybe?",
    "The frigo servers send their regards. Your family keeps wondering why your toilet breaks last so long.",
    "Live F, Bleed F, Embrace F. F is all you've got apparently.",
]
GHOST = [
    "Pretending to be busy doing something else because you're cool, ah?",
    "Your membership is hanged by its pinky finger through some totally unrelated messaging in the group.",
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
    "Your wincon list fits on a post-it. Any particular Middle East affiliation?.",
]
WINCON_MID = [
    "A serendipitous mix of 'I have a plan' and 'I hope I can be ignored'.",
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
    "Thieves walk among us. Some of them have your former unicums.",
    "Your unicums, now in somebody else's trophy case. Sleep tight.",
]
THIEF_ALSO = [
    "And you? You're no saint, you stole from others too.",
    "You definitely picked other players' pockets too."
]

SVERG_NONE = [
    "Not a single virgin Pokémon was deflowered by you. Feeling like that makes Tel Aviv Happy?",
    "Not one sverginata in one whole year. Some people make history. You make the background noise.",
    "Seriously? Not even one cesso? Lowkirk more edgy than anything else.",
]
SVERG_ONE = ["Just one cesso sverginated. Better than nothing I guess."]
SVERG_MANY = [
    "A true sverginator. Society is concerned, although most players appreciate.",
    "You can smell a virgin even before typing /showteam in the sd chat. Woah dude.",
    "You definitely tried to make a name for yourself among the sverginators."
    ]

CHINOTTO_HIGH = [
    "Chinotto in its purest form: you almost smell like mandarines and Calyrex forms.",
    "Your wincons definitely baffle the other players every time. You do you.",
]
CHINOTTO_LOW = [
    "Do you sleep with a Netanyahu plush or something?",
    "So mainstream you basically look like a Taylor Swift fan.",
    "Tragically mainstream. Trying to impress Tel Aviv as a daily endeavor, possibly.",
]
CHINOTTO_MID = [
    "Mildly eccentric. Midstream with a slight tad of cessi.",
    "You're no Israel nor porcellino, make up your mind bro."
    ]

WINRATE_HIGH = ["You win quite a lot. Don't act like it's actually something.",
                "Top of the winrate food chain. Want a pat pat on the back?"]
WINRATE_LOW = ["Damn, competing with defava for the lowest winrates uh?",
               "Your winrate is a cry for help. Cortisolo molto alto."]
WINRATE_MID = [
    "Quite average, nothing fancy, almost a coin flip.",
    "Mid winrate, probably going for volume. Cortisolo mostly alto."
    ]

SVERG_FEW = [
    "A couple of virgin mons fell for you. Don't let it go to your head.",
    "Just enough sverginated cessi to cleanse your Israeli tendencies."
    ]
SVERG_TOP = [
    "One of the group's designated deflowerer. Cessi lock their doors when you log in.",
    "Hope you find meaning in something else other than sverginating cessi."
    ]

FAIL_NONE = ["Not a single wincon failed. Liar, or you never bet on anything."]
FAIL_ZERO = [
    "Man, you really tried with {mon} uh? 0/{n}. Just give it up...",
    "{mon}, {n} times, never once a win. Is the denial phase still going?",
    "0/{n} with {mon}. It's not a wincon, it's a cry for help.",
]
FAIL_ZERO_BIG = [
    "lol {mon}? {n} times? Zero wins. Basically autowin for the others.",
    "0/{n} with {mon}. At this point it's not bad luck, it's a lifestyle.",
    "{n} attempts with {mon} and not a single win. Bleeding won't stop.",
]
FAIL_MANY = [
    "This is a carnage.", "I can't even look at this."
    ]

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


# ---- frigante profiles (wrapped_profiles.py) ----
# key: (title, clause used when stitching combos, one-liner for a single profile)
PROFILE_TEXT = {
    'protector': ('The Protector', 'hide behind Protect like it is a personality',
                  "Why attack when you can click Protect and watch the other three kill each other? Cowardice is a strategy, and you wrote the book on it."),
    'israeli': ('The Israeli Soldier', 'spam Recover on a strong wincon and have never touched a cesso in your life',
                "Heal, semini, heal, win with a sensible Pokémon, repeat. Cessi are not on your conscience. You deservedly get the hate."),
    'miracle': ('The Miraculously Still In The Group', 'barely play and nobody has had the heart to kick you out',
                "You played so few frigo that we had to check you were still alive. Somehow you are still in the group. Miraculous."),
    'ronaldinho': ('The Ronaldinho', 'used to be the star, but the magic is gone',
                   "You used to be the main character. Now you show up once in a blue moon and it's meh. The smile is still there, the legs are not."),
    'trying': ('The Trying-My-Best', 'play more and more and get paid back in losses',
               "More games than ever, worse winrate than ever. Nobody can say you are not trying. Everybody can say you are not winning."),
    'grinder': ('The Grinder', 'treat frigo like a full-time job',
                "Frigo is not a hobby for you, it is a lifestyle. HR would like a word about your hours."),
    'pillar': ('The Pillar', 'are there week after week, year after year, doing perfectly average',
               "Same rhythm as last year, same results as everyone else. The load-bearing wall of the frigo society: boring, essential."),
    'upcoming': ('The Up And Coming', 'are climbing the ranking while everyone else is asleep',
                 "More games, same or better results, and a ranking that keeps going up. Nobody is actually afraid though."),
    'sniper': ('The Sniper', 'win more often than the odds allow',
               "In a game that is basically a coin flip with four sides, you keep landing on yours. Suspicious. Admirable. Mostly suspicious."),
    'deflowerer': ('The Sverginator', 'take the virginity of every Pokémon in sight',
                   "If a Pokémon has never won, you are the one who takes it there. A first time for them, a routine for you."),
    'fading': ('The Fading Out', 'are slowly disappearing from the group chat',
               "Every month a tad fewer games. At this pace we will see you again in 2031, as a ghost."),
}

# hand-written lines for the combos that are likely to happen (key: frozenset of profile keys)
PROFILE_COMBOS = {
    frozenset(['deflowerer', 'grinder']): (
        "The Grinder Sverginator",
        "So many games, so many virgin Pokémon that fell for you. Quantity has a quality all its own."),
    frozenset(['deflowerer', 'grinder', 'trying']): (
        "The Tireless Sverginator",
        "A truly enormous amount of games, a pile of virgin Pokémon taken, and a winrate that still cries in a corner. Heroic."),
    frozenset(['grinder', 'trying']): (
        "The Hamster Wheel",
        "You run faster and faster and the winrate does not follow. Congratulations on the cardio."),
    frozenset(['grinder', 'pillar']): (
        "The Frigo Institution",
        "Always there, always average, always playing. They will build a statue of you. A beige statue."),
    frozenset(['israeli', 'pillar']): (
        "The Quiet Professional",
        "Reliable like a pillar, healthy like a Recover spammer, clean like a no-cesso record. Effective, if you show up."),
    frozenset(['pillar', 'protector']): (
        "The Fortress",
        "Always there, always behind a Protect. Nobody has ever seen you move."),
    frozenset(['israeli', 'protector']): (
        "The Iron Dome",
        "Protect, Recover, Protect, Recover. Nothing gets in, nothing gets out, nobody has fun."),
    frozenset(['sniper', 'upcoming']): (
        "The Rising Sniper",
        "Climbing the ranking and winning more than your share while doing it. The old guard has noticed, but they probably don't care."),
    frozenset(['pillar', 'sniper']): (
        "The Steady Hand",
        "Regular as a clock and deadlier than the average. The clock also wins."),
    frozenset(['grinder', 'sniper']): (
        "The Machine",
        "A mountain of games and a winrate above the field. This is not luck, this is a problem."),
    frozenset(['fading', 'ronaldinho']): (
        "The Retired Legend",
        "Former star, current rumour. Your jersey is hanging in the rafters and nobody remembers the last time you played."),
    frozenset(['grinder', 'upcoming']): (
        "The Next Grinder",
        "You are playing more every week and climbing the ranking. Someone needs to take your keyboard away."),
    frozenset(['deflowerer', 'sniper']): (
        "The Serial Winner",
        "You win a lot and you win with Pokémon that never won before. Show-off."),
    frozenset(['deflowerer', 'pillar']): (
        "The Respectable Deflowerer",
        "Steady, regular, average, and virginity is not safe around you. Quiet ones are the worst."),
}

COMBO_CONNECT = ['and on top of that', 'but also', 'and, plot twist,', 'while at the same time', 'and let us not forget that it']

GUNK_MISSER = [
    "Gunk Shot is 80% accurate. Statistically, you are not. The odds are officially against you, in a way that is not random.",
    "Your Gunk Shot misses way more than anybody else's, and we checked the maths: this is not bad luck, this is you.",
    "Others miss because of bad luck. You miss because the universe has an opinion about you.",
]
