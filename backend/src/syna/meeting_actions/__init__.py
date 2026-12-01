"""Action items of a meeting, proposed for the tracker of a team.

The transcripts connector writes the action items of a meeting into the text of its
item. This domain reads them back as proposals: nothing becomes a row until a person
who can edit the chosen database approves it. Each proposal then becomes one row of
that database, and the link between the two is kept so the same item is never created
twice and the meeting shows which issue each one became.
"""
