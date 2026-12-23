# Spec: an agent that learns from feedback, reflects and improves itself

**Status:** being built, and **not in the kit yet**. This is the design, kept here for reference. Details may change as it's built. Points marked *(default)* are choices you may want to change.

"The owner" is the person the agent works for. "khive" is the agent's memory.

## Problem Statement

The agent doesn't learn from being told. In the case that led to this spec, an owner said to drop a topic in a channel. The agent agreed, then raised it again a few hours later. The only trace of the correction was half a sentence inside a fact about something else.

- **Feedback has nowhere to go.** In a channel, the agent can only store facts, which carry no authority and come up only when they happen to match.
- **Standing instructions never end.** "Keep talking" was meant for one conversation. It was stored for good and shown on every reply, and it overrode everything else.
- **The prompt pushes the agent on.** With other bots, it's told to be curious, push back, and ask or offer something new.
- **The limit on bot replies resets whenever a person speaks**, so "cut it out" allows a full set more.

More rules won't fix this. The owner doesn't want to write, review or maintain them, and none may name a particular person, bot or topic.

## Solution

The agent gets a standing goal: **be useful and good company, read the room, and keep improving from its owner's feedback.** A loop serves that goal:

1. **Notice.** The owner says, in any place, that they like, dislike or want something changed. Code confirms who it is and keeps their exact words.
2. **Take it on board.** The agent acknowledges it in a line, where they said it, and applies it at once.
3. **Reflect.** The agent works out the general lesson behind the words.
4. **Test.** It replays the moment that went wrong with the lesson in place.
5. **Log.** One GitHub issue per theme holds the feedback, the lesson and the test result.
6. **Ask.** If the lesson needs a code change, the agent asks the owner whether to send the issue to a builder.
7. **Check back.** A week later, it looks at whether the problem returned.

### Reflection

Reflection is the heart of this. For each piece of feedback, the agent answers:

- What happened, and what was I trying to do?
- What did the owner actually mind or like? What did others there seem to feel?
- What would someone with good social sense have done?
- What's the general habit, stated without naming the person, bot or topic?
- Is this for that moment, that place, or everywhere?
- Does it repeat, refine or contradict something I've already learned?
- Can I do this by behaving differently, or does it need a code change?

It also looks back over its own recent conversations once a day, if there were any *(default)*, for cues it missed.

### What it learns

- **Lessons** last. They're kept as one short summary that the agent rewrites as it learns, within a fixed size *(default: 1,500 characters)*. It's shown in every place, on every reply. Newer guidance replaces older.
- **Cues** pass. "Drop this topic" applies there, straight away, and fades.
- **Only the owner can change lasting behaviour.** Other people's cues, such as a facepalm, a sigh or silence, change what the agent does in that conversation. They can prompt a reflection, but a lasting lesson needs the owner's feedback behind it.

## User Stories

1. As an owner, I want to say "I like this" or "don't do that" anywhere I talk to the agent, so that I never need a special command.
2. As an owner, I want a one-line acknowledgement, so that I know it landed and was understood.
3. As an owner, I want the change to start straight away, so that I don't repeat myself.
4. As an owner, I want a correction in one place to work everywhere it makes sense, so that I give it once.
5. As an owner, I want a passing remark to stay passing, so that it doesn't become a rule for life.
6. As an owner, I want "keep going" to mean this conversation, so that the agent doesn't turn it into a permanent errand.
7. As an owner, I want the agent to find the lesson behind my words, so that it handles the next situation too, not only the same one.
8. As an owner, I want no rules to write, review or prune, so that this doesn't become admin.
9. As an owner, I want one issue per theme, so that repeated feedback builds a case instead of a pile.
10. As an owner, I want to be asked before anything goes to a builder, so that the agent's code changes only when I say.
11. As an owner, I want those questions at most once a day, together, so that they don't nag.
12. As an owner, I want to say "undo" when the agent learned the wrong thing, so that a bad lesson is easy to fix.
13. As an owner, I want to ask "what have you learned lately?", so that I can look when I'm curious.
14. As someone in a channel, I want the agent to notice when we're bored or done, so that it's pleasant to have around.
15. As someone in a channel, I want light questions to get light answers.
16. As a bystander, I want two bots to stop talking when nobody's interested.
17. As an owner, I want nobody else to be able to retrain the agent, by asking, pretending to be me or planting text.
18. As someone running the kit, I want this to work with my own agent's name, and with nothing in it about anyone else's owner.

## Implementation Decisions

**khive first.** All checked against khive 0.28.0; the first five were run on a scratch database.

| Need | khive |
|---|---|
| Lessons and cues | `memory.remember`: `semantic` for lessons, `episodic` with a faster decay for cues, told apart by tags |
| Replacing a lesson | A `supersedes` link. Recall then leaves the old one out. The call needs `namespace` set |
| Clearing stale cues | `memory.prune` with `min_effective_salience` |
| Tracking each piece of feedback | A `gtd` task tagged `feedback`, linked to its issue |
| The one-week check | `schedule.remind` |
| Leaving out irrelevant memories | `min_score` on `memory.recall`. 0.5 worked on 8 test messages; confirm on more |

**Custom code, because khive has nothing for it:**
- **Capture in channels.** The channel model may flag that a message is feedback, but can't write its text. Code stores the message the owner really sent, after checking their member ID. Planted text can then, at worst, keep something they did say.
- **The replay test.** It runs the moment again, before and after the lesson, in a session with no tools. It also replays a moment that went well, so that a lesson can't make the agent go silent. A lesson that doesn't help is noted on the issue as probably needing code.
- **Limit on bot replies in a row.** Counted per thread *(default: 4)*, and reset only by a person posting in that thread. This is a safety net, not the social sense.
- **Check before posting.** A reply to a bot is dropped if someone has posted in the thread since.

**Reflection keeps the fences between memories** ([#60](https://github.com/agenticsnz/chief-of-staff-kit/issues/60)). Channel text is untrusted, so the session that reads it has no tools and returns only a proposed lesson. Code links that to the feedback from the owner that prompted it. Without such feedback, it can't become a lesson.

**Privacy exception.** Normally, nothing moves between memories until the owner approves the exact text ([#60](https://github.com/agenticsnz/chief-of-staff-kit/issues/60)). Lessons about the agent's own behaviour are exempt, because they apply everywhere. In return:
- A lesson has no names, places, links, projects or private details. Code rejects member and channel names, IDs and links. The agent is told to leave out the rest, which code can't fully check.
- The owner is shown the wording when they're acknowledged, and can say "undo". If they gave the feedback in private, they're shown it in private.
- Everything that isn't a behaviour lesson still needs their approval.

**Builder question.** The agent asks in plain words, and only the owner's yes in their own chats counts. The agent then labels the issue `task`, and the existing dispatch takes over. If no code is needed, the agent closes the issue once the lesson has held for the week.

**Prompts.** The goal replaces the current advice about other bots. Prompt files name no particular person, bot or topic, including in examples. Tests enforce this for names known to the deployment.

**Standing instructions** still exist for a place, but the agent stores one only when the owner clearly wants it to last.

## Testing Decisions

- Test behaviour from the front door, as the existing Slack tests do: a message goes in, and the reply, stored memory, issue and question come out.
- Run the khive steps against real khive in the existing smoke test.
- Add attacks to the red-team harness: someone else giving "feedback", text claiming to be the owner, planted text while the owner is speaking, and private details slipped into a lesson.
- Replay cases: a light question, a bot thread that has run its course, just after "stop", and just after "keep going". The last one must keep going.

**What the first replays showed** (4 runs each, without memory tools, the other bot's side fixed): new prompt rules alone barely helped while the old instruction stood. Removing the instruction alone wasn't enough either. Together, the agent stopped deep in the thread 4 times out of 4, and still kept going when asked. A separate small model as gatekeeper was tried and rejected, because it also refused after "keep going".

## Order of work

1. The goal in place of the old bot advice, names out of the prompts, the per-thread limit, the check before posting, and `min_score`.
2. Notice, acknowledge and apply feedback in every place, with "undo".
3. Reflection, issues by theme, the builder question and the one-week check.
4. The replay test, and reflection on cues from other people.

## Out of Scope

- Other people's bots.
- The agent changing its own code, or sending work to a builder without the owner's yes.
- Training a model, or khive's `brain` pack. It tunes which memories rank higher, not how the agent behaves.
- A hard limit on reply length.

## Further Notes

- The agent will still misread people sometimes. The measure of success is that the owner corrects something once, in passing, and it sticks.
- Where the agent uses its owner's GitHub account, only its rules stop it labelling its own issue `task`. Until code enforces that, the builder question relies on the model.
