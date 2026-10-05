# Brief §10 — User & collaboration system

```
Network Security Notes
Shared with:  Rahul
Permissions:  ✓ View  ✓ Quiz  ✓ Flashcards  ✗ Edit  ✗ Reshare  ✗ Download
```

The brief's example is now exactly what the share form produces. A share says **what the other
person gets** (the items) and **what they may do with it** (the permissions), and the owner can
change either at any time.

## 1. Items and permissions

| Items: what they get | | Permissions: what they may do | |
|---|---|---|---|
| **Lecture** | the recording or document, its transcript, its search passages | **View** | open it and read what is shared (always on) |
| **Summaries** | summaries, chapters, concepts, glossary | **Interact** | take its quizzes, review its flashcards, chat with it, explain it back |
| **Notes** | the study notes | **Copy** | copy it into their own library |
| **Report** | the lecture report | **Download** | the PDF report, notes, Anki deck, transcript |
| **Flashcards** | the deck | **Reshare** | share it on, never with more than they hold |
| **Quiz** | the questions | **Edit** | rename and regenerate it |
| **Knowledge graph** | the typed graph | | |

The brief's example, *View + Quiz + Flashcards*, is the items **quiz** and **flashcards** with
**view** and **interact**.

Code: `Grant`, `Access` and `share_grant` in
[`services/learning/store.py`](../../services/learning/store.py). Every lesson endpoint states what
it needs:

| Endpoint | Needs |
|---|---|
| `GET /api/lessons/{id}` | view; the response carries only the shared items |
| passages, media, chat | lecture (+ interact for chat) |
| quiz attempt, adaptive practice | quiz + interact |
| cards, review, deck stats | flashcards (+ interact to review) |
| explain it back | summary + interact |
| report | report; the PDF also needs download |
| notes.md, transcript, .apkg | download + notes / lecture / flashcards |
| share | reshare; `PUT /api/shares/{id}` is the owner's |
| copy | copy |
| rename, regenerate | edit |
| delete | owner |

A refusal says which part is missing (*"The lecture of this lesson isn't shared with you"*). The
browser hides the tabs a share doesn't cover, replaces the player with a note when the lecture isn't
shared, and shows downloads only with the download permission.

### Passing a share on

A reshare can't pass on more than its sharer holds (403, naming what's extra), and **holds only
while the sharer does**: what B passed to C is `C's share ∩ B's grant`, re-evaluated on every request.
So when the owner narrows B, C narrows with it; if nothing is left, C loses the lesson. Several
shares to one person (directly and through a group, say) add up.

### Shares made before §10

They had one level (view / reshare / edit). A share without the new fields keeps exactly its old
meaning: view → view, interact, download; reshare adds reshare; edit adds edit; all items. The API
still accepts `permission` on its own, so older clients work. A lesson's summary label (`access`)
is still one word, for the library cards.

## 2. Copy

`POST /api/lessons/{id}/copy` (copy permission) makes the learner their own lesson, titled
*"… (copy)"*. It contains only the items they were given: quiz questions and flashcards are cloned,
the notes and summaries copied, and the uploaded file re-encrypted under a key of its own, so either
lesson can be deleted without touching the other. Nobody's progress comes along. If the lecture
came along, the copy is indexed for search and chat. Its provenance records `copied_from`.

## 3. Connections, profiles and blocking

**States** (the brief's four, plus the two directions of pending):

| State | Meaning | Who sees it |
|---|---|---|
| `none` | no relation | |
| `outgoing` / `incoming` | **pending**, sent by you / to you | both |
| `connected` | **accepted** | both |
| `rejected` | **rejected** by the other person | the requester; they can't ask again, but the other person can still connect |
| `blocked` | **blocked** by you | the blocker only |

Being blocked looks like the blocker doesn't exist. The blocked person can't find them (search, by
username, profile all give 404), request a connection, or message them. Blocking ends any connection
and withdraws what the blocker had shared with them directly. Unblocking restores nothing
automatically. Blocked people are listed in Community, each with an Unblock button.

**Profile:** user ID, unique username, display name, bio, institution, course and interests (up to
12). *Who sees your profile* is either everyone signed in or connections only. Name and username
always show, so people can still be found. A person's page (`#/person/{id}`) shows their profile as
the viewer may see it, mutual connections, the topics you both study, and Connect / Message /
Remove / Block.

## 4. Lesson references in messages (§10.2)

> *"Can you explain the third concept from the lecture?"*
> The system could attach: Lecture: OSPF Fundamentals · Timestamp: 18:42

A private message can carry a reference. The 📎 button opens a picker with a lesson, a time or page
(*18:42*, *p. 14*) and a concept. The composer previews what will be attached. With no time or
concept chosen, *"the third concept"* in the text picks the lesson's third concept and its timestamp.

```
📎 Lecture: Introduction to Machine Learning
   Timestamp: 2:20
   Concept: loss function
   Open in the lesson →
```

- The sender must be able to open the lesson (else 404). The learning service resolves the reference
  (`/internal/lessons/{id}/reference`); the chat service stores it encrypted, like the message body.
- For the recipient, *Open in the lesson* opens the lesson at that moment. That needs access, checked
  each time the thread is read, so a reference starts working once the lesson is shared. Without
  access the card says *"Not shared with you — ask for it to be shared to open it."*
- A reference carries the lesson title, the locator and the concept name, nothing more. It never
  leaks material the recipient hasn't been given.

## 5. Tests and live check

[`tests/test_collab.py`](../../tests/test_collab.py), 7 tests:

- the brief's example share, endpoint by endpoint;
- legacy levels;
- reshare bounds and narrowing propagation;
- copy, including file independence after the original is deleted;
- rejected and blocked states;
- profile visibility;
- message references (ordinal concept, timestamp, page, bad input, a lesson the sender can't open).

A Phase 1 test was updated: a declined request now shows as *rejected* to the requester (it used to
look like *none*).

Live run on the multi-process platform (ports 8200–8205, Chromium), as three users:

1. Rahul found the owner by username and the owner accepted.
2. The owner shared quiz + flashcards with view + interact. The access list reads *"Flashcards, Quiz
   · View, Interact"*.
3. Rahul saw only the Overview, Quiz, Adaptive and Flashcards tabs, with *"The lecture itself isn't
   shared with you — only Flashcards, Quiz"*. `#/…/notes` fell back to the overview.
4. The owner messaged *"Can you explain the third concept from the lecture?"* with a reference. It
   resolved to *loss function · 2:20*. A second reference was at 1:05.
5. Rahul's thread showed both cards with working links.
6. Rahul's profile was set to connections only: the owner saw institution, course and interests, and
   Eve saw *"shows their profile to connections only"*.
7. Rahul blocked Eve. Eve then got *User not found* for Rahul, and Community listed *Blocked (1)*.

There were no console errors, and no horizontal overflow at 390 px on the share, messages (with the
picker open), person and profile pages.
