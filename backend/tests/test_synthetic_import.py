from pathlib import Path

import pytest

from monitor.reporter import JobFailure, JobLog, JobResult
from monitor.synthetic_import import import_enrollments

FIXTURES = Path(__file__).parents[2] / "fixtures"
HEADER = "learner_id,program_code,active\n"


@pytest.fixture
def run_import(tmp_path):
    def run(content: str | bytes) -> JobResult:
        path = tmp_path / "enrollment.csv"
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        return import_enrollments(str(path), JobLog())

    return run


def test_good_fixture():
    log = JobLog()
    result = import_enrollments(str(FIXTURES / "enrollment-good.csv"), log)
    assert result == JobResult("Accepted 2 synthetic enrollment rows", 2)
    assert log.excerpt == "Loaded CSV source\nAccepted 2 rows"


def test_bad_fixture():
    with pytest.raises(JobFailure, match="^Duplicate learner_id on CSV line 3$"):
        import_enrollments(str(FIXTURES / "enrollment-bad.csv"), JobLog())


@pytest.mark.parametrize(
    "content",
    [
        HEADER + "L001,DEMO01,true",
        HEADER + "L001,DEMO01, TRUE \n",
        HEADER + "L001,DEMO01,False\n",
        HEADER.replace("\n", "\r\n") + "L001,DEMO01,true\r\n",
        HEADER + '"L,001","DEMO ""01""",true\n',
        b"\xef\xbb\xbf" + HEADER.encode() + b"L001,DEMO01,true\n",
    ],
)
def test_accepted_variations(run_import, content):
    assert run_import(content) == JobResult("Accepted 1 synthetic enrollment row", 1)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("", "CSV is empty"),
        (HEADER, "CSV has no data rows"),
        ("L001,DEMO01,true\n", "CSV header must be exactly learner_id,program_code,active"),
        ("learner_id,active,program_code\n", "CSV header must be exactly .*"),
        (" learner_id,program_code,active\n", "CSV header must be exactly .*"),
        (HEADER + "L001,DEMO01\n", "Expected 3 columns on CSV line 2"),
        (HEADER + "L001,DEMO01,true,extra\n", "Expected 3 columns on CSV line 2"),
        (HEADER + "L001,DEMO01,true\n\n", "Expected 3 columns on CSV line 3"),
        (HEADER + "  ,DEMO01,true\n", "Blank learner_id on CSV line 2"),
        (HEADER + "L001, ,true\n", "Blank program_code on CSV line 2"),
        (HEADER + "L001,DEMO01,yes\n", "active must be true or false on CSV line 2"),
        (HEADER + "L001,DEMO01,\n", "active must be true or false on CSV line 2"),
        (HEADER + "L001,A,true\n L001 ,B,true\n", "Duplicate learner_id on CSV line 3"),
        (HEADER + " L001 ,A,true\nL001,B,true\n", "Duplicate learner_id on CSV line 3"),
        # A quoted line break makes records and lines differ.
        (HEADER + 'L001,"A\nB",true\nL001,C,true\n', "Duplicate learner_id on CSV line 4"),
        # A record that spans lines is named by its first one.
        (HEADER + 'L001,A,true\nL001,"B\nC",true\n', "Duplicate learner_id on CSV line 3"),
        (HEADER + 'L001,A,true\nL002,"B\nC",true,"', "Malformed CSV on line 3"),
        (HEADER + 'L001,"DEMO01,true\n', "Malformed CSV on line 2"),
        (HEADER + 'L001,"DEMO"01,true\n', "Malformed CSV on line 2"),
        (HEADER + f"L001,{'x' * 200_000},true\n", "Malformed CSV on line 2"),
        (HEADER.encode() + b"L001,\xff,true\n", "CSV is not valid UTF-8"),
    ],
)
def test_rejected_files(run_import, content, message):
    with pytest.raises(JobFailure, match=f"^{message}$"):
        run_import(content)


def test_unreadable_file_does_not_reveal_its_path(tmp_path):
    with pytest.raises(JobFailure) as missing:
        import_enrollments(str(tmp_path / "absent.csv"), JobLog())
    assert str(missing.value) == "CSV could not be read (FileNotFoundError)"
    with pytest.raises(JobFailure) as directory:
        import_enrollments(str(tmp_path), JobLog())
    assert str(directory.value).startswith("CSV could not be read (")
    assert str(tmp_path) not in str(directory.value)
