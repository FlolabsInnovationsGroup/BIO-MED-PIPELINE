"""Guard the three v0.3.1 frontend fixes against accidental regression."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def source(name):
    return (ROOT / name).read_text(encoding="utf-8")


def test_single_native_download_picker_and_retry():
    script = source("v2/shelf-ui.js")
    assert "showOpenFilePicker" not in script
    assert "input.click();" in script
    assert "$('choose-downloads').addEventListener" in script
    assert "$('retry-upload').addEventListener" in script
    assert "state.selectedFiles" in script


def test_redundant_select_shelf_button_removed():
    script = source("v2/shelf-ui.js")
    assert "Select Shelf</button>" not in script
    assert 'title="Open shelf file slots"' in script
    assert 'data-select-type="single"' in script


def test_analysis_uses_original_generated_html():
    script = source("v2/app.js")
    assert "reportForJob(id,job.result)" in script
    assert "Open full EEG HTML report" in script
    assert "Open full longitudinal HTML report" in script
    assert "Open athlete HTML report" in script
    assert "renderSingle(" not in script
    assert "rowsTable(" not in script
    assert "comparative_analysis.csv" in script


def test_unchanged_navigation_and_in_modal_status():
    page = source("Index.html")
    for tab in ('library', 'analysis', 'advanced'):
        assert f'data-tab="{tab}"' in page
    assert 'id="import-status"' in page
    assert 'id="retry-upload"' in page
    assert 'id="native-file-picker"' in page


def test_ai_processing_offers_team_and_longitudinal_reports_only():
    script = source("v2/app.js")
    assert "Select / Drag Athlete results" not in script
    assert 'data-advanced-type="athlete"' not in script
    assert 'data-advanced-type="team"' in script and "Select / Drag Team results" in script
    assert "Longitudinal reports · drag into AI processing" in script


def test_ai_processing_has_no_html_file_picker():
    page, script = source("Index.html"), source("v2/app.js")
    assert 'id="choose-ai-report"' not in page and 'id="ai-report-file"' not in page
    assert "Choose HTML file" not in page and "selectAIFile" not in script


def test_team_result_shows_one_separate_report_per_athlete():
    script = source("v2/app.js")
    assert "function showTeamResults(" in script
    assert "data-download-report-html" in script and "data-download-report-md" in script
    assert "separate athlete report(s)" in script


def test_guided_intake_is_an_extra_front_door():
    """Owner 2026-12-06: one chat fills every pipeline; the manual pipeline pages stay unchanged."""
    import re
    page, script = source("Index.html"), source("v2/atlas.js")
    assert 'data-view="intake"' in page and 'id="view-intake"' in page
    assert "const ATLAS_VIEWS = ['atlas', 'pipeline', 'intake', 'reports', 'ai', 'architecture', 'body', 'schedule', 'health', 'viz'];" in script   # Imaging tab removed, Architecture added (owner 2026-12-13); buddies 2026-12-15; Athlete Visualization Buddy 2026-12-15 20:00Z
    # Every intake element the script uses exists in the page.
    for el in set(re.findall(r"\$\('(intake-[a-z-]+)'\)", script)):
        assert f'id="{el}"' in page or f'id="{el}"' in script, el   # static, or rendered by the script
    # Same click handler and endpoints as the pipeline directory; the manual page keeps its own listener.
    assert "$('atlas-tree').addEventListener('click', treeClick);" in script
    assert "if (st.intake.pid) treeClick(e);" in script
    # Answers fill the same entry forms and are saved with the same functions as the pipeline pages.
    for call in ("post('/v3/jobs/validate', body)", "post('/v3/jobs', body)", "post('/v2/jobs', {mode: 'athlete'",
                 "`/v2/athletes/${st.intake.athlete_id}/recordings`", "post('/v3/teams', {name:", "post('/v3/athletes', {team_id: team.id",
                 "post('/v3/ai/jobs'", "body.innerHTML = entryForm(part, m); wireEntry(part, m);",
                 "await saveEntry(st.intake.athlete_id, m, part, role)", "await saveFileEntry(st.intake.athlete_id, m, part, role)",
                 "await sendCheckin(st.intake.athlete_id, role)", "post(`/v3/shelves/${shelf.id}/fixture`"):
        assert call in script, call
    # Manual entry dialog uses the same extracted wiring.
    assert "$('atlas-entry-body').innerHTML = entryForm(part, m);" in script and script.count("wireEntry(part, m)") == 3
    # Uploads in the intake are "+" buttons, not bare "Choose file" inputs.
    assert 'class="intake-plus-btn" aria-hidden="true">+</span>' in script
    # Owner examples: P02 asks how many baselines; P08 asks about a flight; HRV asks for heart rate data.
    assert "How many baseline EEG recordings will you add" in script
    assert "Did the athlete fly before this day?" in script
    assert "please upload the heart rate data" in script


def test_protocol_button_moved_to_the_scheduling_buddy():
    """Owner 2026-12-15 06:13Z: "delete the create ideal training protocol" from AI Analysis; schedules are made and edited
    in the Scheduling Buddy. Enter as coach leads to big buttons for Bio-Med, 3D Analysis, Scheduling and Health Flo."""
    page = (ROOT / 'Index.html').read_text(encoding='utf-8')
    script = (ROOT / 'v2' / 'atlas.js').read_text(encoding='utf-8')
    sched = (ROOT / 'v2' / 'schedule.js').read_text(encoding='utf-8')
    assert 'ai-protocol' not in page and 'Create ideal training protocol' not in page and "'/v3/ai/protocol/'" not in script
    assert '<title>Athletic Performance Intelligence</title>' in page and 'id="entry-title">Athletic Performance Intelligence<' in page
    for buddy in ('biomed', 'body', 'schedule', 'health'):
        assert f'data-buddy="{buddy}"' in page
    for label in ('Team Input and Bio-Med Center', '3D Analysis Buddy', 'Scheduling Buddy', 'Health Flo'):
        assert label in page
    assert 'data-view="body"' not in page                # the 3D Body moved out of the side menu to a buddy button
    for el in ('view-schedule', 'view-health', 'sch-cal', 'sch-tree', 'sch-chat-form', 'sch-steer', 'sch-event'):
        assert f'id="{el}"' in page
    import re
    ids = set(re.findall(r"\$\('([a-z0-9-]+)'\)", sched))
    missing = [i for i in ids if f'id="{i}"' not in page]
    assert not missing, missing


def test_3d_brain_lives_in_the_eeg_workspace():
    """Owner 2026-12-13: the Imaging tab, its scans and body map are removed; the 3D brain is the EEG workspace's
    "3D Brain" tab (#brain). Every element the script reaches by id is in the page or rendered by the script."""
    import re
    page, script = source("Index.html"), source("v2/brain3d.js")
    assert 'data-view="imaging"' not in page and 'id="view-imaging"' not in page and 'imaging' not in script
    assert not (ROOT / "v2" / "imaging.js").exists() and not (ROOT / "v2" / "imaging.css").exists()
    assert 'data-tab="brain"' in page and 'id="view-brain"' in page and 'src="v2/brain3d.js"' in page and 'href="v2/brain3d.css"' in page
    for el in set(re.findall(r"\$\('(img-[a-z0-9-]+)'\)", script)):
        assert f'id="{el}"' in page or f'id="{el}"' in script, el
    assert "if(tab==='brain')safe(()=>window.AtlasBrain3D?.load());" in source("v2/app.js")
    assert "if (view === 'imaging') { location.hash = '#brain'; return; }" in source("v2/atlas.js")
    # 3D anatomy (BodyParts3D CC BY 4.0, three.js MIT): module script, vendored renderer and its licence
    three = source("v2/anatomy3d.js")
    assert 'type="module" src="v2/anatomy3d.js"' in page and "./vendor/three-atlas.min.js" in three and "/api/v3/brain3d/anatomy/" in three
    assert (ROOT / "v2" / "vendor" / "three-atlas.min.js").is_file() and (ROOT / "v2" / "vendor" / "three-LICENSE.txt").is_file()
    assert all(f'data-3d="{s}"' in page for s in ("sleep", "wake")) and 'data-3d="structure"' not in page

def test_every_pipeline_opens_its_reports_in_one_window():
    """Owner 2026-12-13: after a run, each pipeline's page offers its HTML reports; the longitudinal report with its
    baseline and testing reports opens in one large window that loads one report at a time (smooth scrolling)."""
    page, script, app = source("Index.html"), source("v2/atlas.js"), source("v2/app.js")
    for el in ("report-window", "rw-title", "rw-meta", "rw-nav", "rw-frame", "rw-prev", "rw-next", "rw-newtab", "rw-close",
               "rw-loading", "rw-eyebrow", "pipeline-reports", "eeg-reports-library", "eeg-reports-analysis"):
        assert f'id="{el}"' in page, el
    assert page.count('<iframe id="rw-frame"') == 1 and 'sandbox="allow-scripts allow-popups"' in page
    # Atlas pipeline pages, the EEG workspace (P02) and the job result all lead to the window.
    assert "renderReportsPanel($('pipeline-reports'), p.id, null, m.id)" in script
    assert "renderReportsPanel(h, 'P02', 'eeg', 'eeg')" in script and "window.Atlas?.eegReports?.()" in app
    assert 'data-rw-open="${esc(rid)}">Open reports</button>' in script
    # Reading order: the run's report, baselines, then testing; one frame whose source changes, unloaded on close.
    assert "(a.group_role === 'testing') - (b.group_role === 'testing')" in script
    assert "$('rw-frame').src = r.html_url;" in script and "$('rw-frame').src = 'about:blank';" in script
    # The EEG panel leads to the 3D brain (owner could not find the tab): a button in the panel and on each comparison.
    assert '<a class="primary-button small-btn" href="#brain">Open the 3D brain</a>' in script and "data-rw-brain=" in script
    # Owner 2026-12-13 "the 3D brain should be in the neurobuddy report": an EEG comparison's window opens on its brain.
    assert 'id="rw-brain"' in page and "window.AtlasBrain3D.renderReport($('rw-brain'), r.report_id)" in script
    assert "{brain: true, report_id: root.report_id" in script and "showRW(brain && hit === root ? 0" in script
    b3 = source("v2/brain3d.js")
    assert "api(`/v3/brain3d/reports/${encodeURIComponent(reportId)}`)" in b3 and "if (gone()) return;" in b3
    assert "window.AtlasBrain3D?.closeReport()" in script      # Next / close stop the brain's drawing
    # The 3D brains stop drawing while off screen.
    assert "if (!this.onScreen) return;" in source("v2/anatomy3d.js")


def test_enter_as_coach_leads_to_buddy_buttons_not_tabs():
    """Owner 2026-12-15 07:30Z: the buddies are buttons like Enter as coach / athlete, and Enter as coach leads to them."""
    page = (ROOT / 'Index.html').read_text(encoding='utf-8')
    script = (ROOT / 'v2' / 'atlas.js').read_text(encoding='utf-8')
    card = page[page.index('id="entry-buddies"'):page.index('id="entry-athlete"')]
    for buddy in ('biomed', 'body', 'schedule', 'health'):
        assert f'class="entry-option" data-buddy="{buddy}"' in card
    assert 'buddy-tab' not in page and 'role="tablist"' not in page[page.index('class="buddy-bar"'):][:600]
    assert 'data-entry="buddies"' in page
    assert "if (v === 'coach' || v === 'buddies') return showEntry('buddies');" in script


def test_ai_analysis_is_its_own_buddy():
    """Owner 2026-12-15 20:35Z: "make the AI Analysis its own buddy - call it the Advanced Analysis Buddy"."""
    page = (ROOT / 'Index.html').read_text()
    script = (ROOT / 'v2' / 'atlas.js').read_text()
    assert 'data-buddy="ai"' in page and '<strong>Advanced Analysis Buddy</strong>' in page
    assert 'data-view="ai"' not in page                                    # no longer a side tab of the Team Input and Bio-Med Center
    assert 'id="view-ai"' in page and '<h1>Advanced Analysis Buddy</h1>' in page   # the same view, moved unchanged
    assert "const SOLO = {ai: 'ai'," in script and "ai: 'Advanced Analysis Buddy'" in script
    btn = page.split('data-buddy="ai"')[1].split('</button>')[0]
    assert '<img' not in btn
    # Owner 2026-12-15 20:36Z: the Bio-Med Buddy is now called "Team Input and Bio-Med Center"
    assert '<strong>Team Input and Bio-Med Center</strong>' in page and 'Bio-Med Buddy' not in page


def test_session_screen_says_what_kind_of_value_it_shows():
    page, script = source("Index.html"), source("v2/atlas.js")
    assert 'id="atlas-session-dialog"' in page and 'data-ses-open' in script
    for words in ('Recorded by the device', 'Calculated', 'Estimated from video, rough', 'Weather nearby', 'no value', 'They do not say that one causes the other'):
        assert words in script


def test_coach_can_email_instructions_and_team_id_from_both_conversations():
    # Owner 2026-12-28: the coach emails the athletes the instructions and the team ID.
    script = source("v2/atlas.js")
    assert "const EMAIL_LABEL = 'Email the instructions and team ID';" in script
    assert script.count("label: EMAIL_LABEL, value: 'email'") == 5
    # one athlete's email holds their private link: only that athlete is on the list
    assert "c.athletes.filter(x => !only || x.athlete_id === only.id)" in script
    assert "if (!only) for (const i of iv.invites" in script
    # the offer comes right after the instructions, before the training city question
    after = script.split("if (await sendTeamInstructions(team, k)) {")[1]
    assert after.index("await offerInvite(team)") < after.index("await cityStep(team)")


def test_email_never_falls_back_to_an_older_address_or_an_older_window():
    script = source("v2/atlas.js")
    dialog = script.split("async function emailTeam(team, only) {")[1].split("async function sendTeamInstructions")[0]
    # the address in the box counts; an unfinished one stops the email instead of using the saved one behind it
    assert "const addr = x => x.typed ?? (x.email || '')" in dialog
    assert "const bad = p.find(x => !good(addr(x)));" in dialog
    assert "p.map(x => x.email)" not in dialog
    # a late answer to an earlier opening does not redraw this one
    assert "const draw = () => {\n      if (!here()) return;" in dialog
