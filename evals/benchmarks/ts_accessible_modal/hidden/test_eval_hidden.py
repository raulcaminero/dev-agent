import re
from pathlib import Path
from devagent.agents.developer import UniversalSyntaxValidator


def test_modal_tsx_syntax_and_a11y():
    modal_path = Path("src/components/Modal.tsx")
    assert modal_path.exists()
    content = modal_path.read_text(encoding="utf-8")

    # 1. Must parse cleanly with Tree-sitter TSX grammar
    syntax_err = UniversalSyntaxValidator.validate("src/components/Modal.tsx", content)
    assert syntax_err is None, f"TSX syntax error: {syntax_err}"

    # 2. Must remove fixed 900px width and use responsive classes
    assert "w-[900px]" not in content, "Fixed w-[900px] width still present"
    assert "w-full" in content, "Missing responsive w-full class"
    assert re.search(r"max-w-(sm|md|lg|xl|2xl)", content), "Missing responsive max-w-* class"

    # 3. Must include dialog a11y attributes
    assert 'role="dialog"' in content or "role='dialog'" in content, 'Missing role="dialog"'
    assert 'aria-modal="true"' in content or "aria-modal={true}" in content, "Missing aria-modal"

    # 4. Must use semantic <button> with aria-label and focus ring
    assert "<button" in content, "Must use semantic <button> for close action"
    assert "aria-label=" in content, "Close button must have aria-label"
    assert "focus" in content, "Close button must define focus state styling"
