"""An exam of the answers: about 100 questions on an invented company, with the right answers.

``syna exam`` tells whether a change made search and Ask better or worse. It measures:

* **search**: whether the right source is first, and among the first five;
* **Ask**: whether the answer has the right facts and dates, and cites the right sources;
* **refusals**: whether it says that a question is not covered, also when the knowledge has
  the answer and the asker may not read it;
* **leaks**: whether anything the asker may not read reached the search results, the model or
  the answer. There must be none.

The questions are in ``data``, the checks in ``cases``. The checks are plain ones (a number, a
name, a cited source), so two runs can be compared. The exam works in a database of its own,
made for it and dropped at the end (``database``): it never reads or changes the real one. The
model is a scripted stand-in (``scripted``) unless another is asked for: with it the exam tells
about search by words, access and what the model is given, not about how a model writes.
"""
