"""The observation record: append-and-flush, so nothing depends on the terminal.

Shared by `roundtrip` and the flash. The flash is the longer and more dangerous
of the two, and the one most likely to lose the terminal it was started from.
"""

from razerfw.core.record import Recorder


def test_each_note_is_on_disk_before_the_call_returns(tmp_path):
    """The whole point. The device being driven stops being a keyboard, and the
    next line may never be written."""
    record = Recorder(tmp_path / "obs.md", monotonic=iter([0.0, 1.0, 2.0]).__next__)
    record.note("first")
    assert "first" in (tmp_path / "obs.md").read_text()
    record.note("second")
    text = (tmp_path / "obs.md").read_text()
    assert "first" in text and "second" in text


def test_notes_carry_an_elapsed_timestamp(tmp_path):
    clock = iter([10.0, 10.5]).__next__
    record = Recorder(tmp_path / "obs.md", monotonic=clock)
    record.note("hello")
    assert "t+  0.500s" in (tmp_path / "obs.md").read_text()


def test_notes_are_also_kept_in_memory_for_the_result_object(tmp_path):
    record = Recorder(tmp_path / "obs.md", monotonic=iter([0.0, 1.0]).__next__)
    record.note("hello")
    assert len(record.notes) == 1 and "hello" in record.notes[0]


def test_a_broken_terminal_or_disk_does_not_abort_the_operation_being_recorded(tmp_path):
    """`Recorder` exists precisely for runs that may lose their terminal -- a
    flash outliving its shell, a device that never re-enumerates. If `note`
    itself dies of that (e.g. `print` raising `BrokenPipeError` on a closed
    stdout), the class that exists to survive the loss would be the thing that
    fails because of it. `notes` must still see the message even when every
    I/O attempt underneath fails."""
    record = Recorder(tmp_path / "obs.md", monotonic=iter([0.0, 1.0]).__next__)

    class ExplodingPath:
        """Stands in for `record.path`: any attempt to open it blows up."""

        def open(self, *_args, **_kwargs):
            raise OSError("disk is gone")

    record.path = ExplodingPath()

    record.note("still recorded")  # must not raise

    assert len(record.notes) == 1 and "still recorded" in record.notes[0]
