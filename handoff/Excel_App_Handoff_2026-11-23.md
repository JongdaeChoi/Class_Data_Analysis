# Excel Data Analysis App Handoff

Handoff date: 2026-11-23 (Asia/Seoul)
From: Class_Excel App
To: Class_Main

## Scope and status

The Excel 2016 app uses VBA for its modeless control panel and native Excel outputs, plus a bundled Python 3.12 runtime. Users do not install Python. The 2026-11-22 Main analysis updates were implemented in both the Excel HTML mockup and the actual release workbook. This handoff does not authorize further feature work or changes to the unrelated Room Setup Request app.

Project root: C:/Users/최종대/Documents/ChatGPT/Class_Data_Analysis
Implementation: excel_app/
Release workbook: excel_app/release/Class1127Excel/Class1127Excel.xlsm
Distribution: excel_app/release/Class1127Excel.zip
Mockup: excel_app/mockup/excel_app.html
User instructions: excel_app/README.md
Requirements: excel_app/PROJECT_SPEC.md
Verification history: excel_app/VERIFICATION.md

The latest release was applied on 2026-11-22. The workbook was closed before and after applying the update. Its existing Sheet3 selection, D6, was preserved. No application code has been changed in the subsequent directory-troubleshooting discussion.

## Implemented workflow

- Five popup tabs: Load, EDA, Preprocessing, Summary, Chart. The actual captions are Korean.
- Load selects the source XLSX and sheet. EDA selects analysis columns and outputs column summaries and numeric statistics.
- Unique values are a separate EDA action: choose a subset of the analysis columns, then output complete independent frequency tables. Missing values appear in the final null row.
- Column renaming updates selectors and selected unique-value columns. Reset restores original column names, selections and source values.
- Preprocessing supports the shared per-column operations, including filling missing values with a specified value.
- Summary modes: raw, per-column, grouped, crosstab and correlation. Count, sum, mean, median and mode can be selected together where applicable. Numeric calculations use eligible numeric values; grouped count counts eligible group rows.
- Crosstabs support counts, row percentages and column percentages. Correlation supports pairwise Pearson and unique-value phi association. Undefined coefficients remain missing rather than becoming zero.
- Conditional chart choices include bar, grouped bar, stacked bar, line, scatter, bubble, heatmap, treemap, pie, sunburst and histogram. Correlations exclude stacked/proportion charts. Matrix charts have a valid slice selector. Users can select the measure in multimeasure and raw summaries.
- Chart controls include dimensions, title, ordering, orientation, decimal precision and legend settings where Excel supports them. PNG export supports native charts and heatmap ranges.
- Outputs stay on the current worksheet at the selected cell. No cell-picker popup or per-command reopening of the app workbook. Same-anchor updates replace owned results; unrelated contents and earlier results are preserved.

## Implementation map

- ExcelAnalysis.bas: VBA request bridge, settings migration, selector remapping, transaction application and view restoration.
- AnalysisToolsForm.code: authoritative runtime-created modeless form. build_form_sources.py generates the importable form/module files. The form remains mouse-resizable.
- AnalysisControlEvents.cls: form event routing.
- CurrentSheetOutput.bas: owned output ranges, chart replacement, heatmap cells, hidden data lifetime and PNG export.
- NativeCharts.bas: native charts and numeric display formatting.
- worker.py: file-based Python requests, saved working snapshot, EDA, preprocessing, summaries and chart data adapters.
- sync_shared.py: copies exact shared analysis.py/workbook.py/matrix_chart.py and extracts pure matrix_summary and chart-model definitions without adding Streamlit to the bundled runtime.
- mockup/today_analysis.js: interactive mockup analysis workflow. Mockup fixtures are illustrative; use the Python release for data validation.
- mockup/sync_chart_preview.py: regenerates chart_editor_preview.html from the shared web editor. Excel UI properties are in the popup; the mock worksheet shows the SVG chart.
- package_bundle.py: validates and packages the closed workbook, runtime, documentation and SHA-256 manifest.

Web app source files were not edited by this Excel implementation. Future shared-function changes require resynchronizing the bundle and rerunning affected parity checks. Do not copy Streamlit UI dependencies into the release.

## Excel 2016 details that must be preserved

1. Treemap, sunburst and histogram use Shapes.AddChart2 on the correct private data sheet, followed by Chart.Location to the output sheet. Creating them directly on the output sheet can bind unrelated selected cells. Location can move successfully while reporting an error on its return value; verify the output shape rather than trusting that return alone.
2. Modern charts may be absent from ChartObjects enumeration after reopening. Use Shapes as well. Their legacy formatting API support is partial; some popup controls are disabled, with additional formatting available through Excel itself. The full web editor is not an identical native Excel implementation.
3. Each owned chart shape stores AlternativeText with the Class1127Data: prefix and its private data sheet name. Pruning must honor the tag even after a user renames the chart. Do not delete a still-referenced hidden snapshot.
4. Heatmaps are editable conditional-format cell tables, not native ChartObjects. Same-anchor heatmap/chart transitions must clear only the prior app-owned result.
5. Preserve the embedded working snapshot and hidden caches. Never replace the user's actual workbook with a synthetic QA workbook.
6. Restore the previously active sheet/cell before updating validation lists; modern-chart creation leaves a chart selected. Restore scroll, events and screen-update state on both success and failure.
7. API keys are not part of this Excel release. AI insights and natural-language commands remain future scope, not completed features.

## Verification completed

Evidence is dated 2026-11-22; it is not a new 2026-11-23 end-to-end run.

- Independent Python QA: all offered chart adapters across summary modes; missing-aware multi-statistics; crosstab percentages; pairwise Pearson and phi; constant-column gaps; header collisions; rename/fill/reset atomicity; source hash preservation; correct chart measure metadata.
- Independent headless Chrome mockup QA: 20 passing checks, including five tabs, current-sheet output, matrix restrictions, SVG/PNG, null-last frequencies, invalidation after preprocessing, resize and narrow/short viewport footers. No JavaScript errors.
- Actual Excel 2016 COM: eleven chart types generated; five-tab form and real button paths exercised; dynamic matrix slice options; rename/reset selector remapping; heatmap/chart replacement; horizontal line chart; PNG export; save and reopen.
- PNG files for bar, heatmap and treemap were inspected and were nonblank.
- Saved modern-chart formulas were inspected in workbook XML and point to retained private snapshots.
- Bundled-runtime scan regression: 22,052 rows; VISITOR 15,763; six date/event cells and chart total correct; source file unchanged.
- Stored VBA was extracted and compared with all five latest source modules. Existing worksheet values, formulas, number formats, snapshot and source/group conditions were preserved.
- Final ZIP/manifest matched the workbook, runtime and documentation. No QA files were included.

Expected date/event regression:

| Date | SECURE | SQUARE | Total |
|---|---:|---:|---:|
| 2021-07-15 | 3670 | 3924 | 7594 |
| 2021-07-16 | 4292 | 3996 | 8288 |
| 2021-07-17 | 3001 | 3169 | 6170 |
| Total | 10963 | 11089 | 22052 |

QA evidence and reproducible scripts are under excel_app/.build:
- qa_today_python.py, qa_scan_regression.py, qa_today_mockup.cjs, qa_vba_source.py
- today-com-result.json, today-extra-result.json, today-release-result.json
- Successful full-chart workbook: today-522b1fe5/Class1127Excel.xlsm
- Successful popup/PNG workbook and images: today-3a12aed3/
- Original pre-update backup: before-today-20261122-113921.xlsm
- Final application backup: before-today-20261122-114253.xlsm

Temporary runtime copies in the QA directories were removed after testing. Do not assume these retained workbooks have their own runnable Python directory. The QA scripts create fresh isolated copies from the real bundled runtime.

## Outstanding directory binding issue

The user explicitly requires this chat's working directory to be Class_Data_Analysis. However, the latest supplied execution context and writable root are Room Setup Request. Read-only commands can use an explicit Class_Data_Analysis workdir; that does not change the host chat binding or grant writes.

On 2026-11-23, list_projects confirmed that local Class 11.27 points to the correct Class_Data_Analysis path. list_threads nevertheless reported Room Setup Request as the cwd of both Class_Excel App and Class_Main. The separate Class chat reported Class_Data_Analysis correctly. Moving Class_Excel App to its existing Class 11.27 project through the app tool succeeded as a membership operation but did not change cwd. The user screenshot already showed correct project membership. Do not ask the user to repeat that ineffective move, or claim the working directory was repaired.

No available tool has changed the existing chat's execution root. For continuation, verify the actual cwd and writable scope before any edits. An existing correctly bound chat or a new chat under the correct local project is an alternative, but do not create a new chat without the user's request. Do not modify internal Codex databases or unrelated Room Setup files to force a path change.

## Continuation rules and next actions

- Read this project's AGENTS.md and excel_app/AGENTS.md, current spec and style guidance before changes. Resolve the execution-folder mismatch first.
- Preserve unrelated web code, source XLSX files, saved user outputs and embedded snapshots.
- Use Excel COM for Excel testing; the user explicitly stopped Computer Use. Routine Excel access was authorized. If temporary VBA project access is needed, restore the prior registry value afterward. Do not change macro security globally or terminate unrelated Excel processes.
- The user's latest request is this handoff, not a new feature implementation. Report receipt and status; ask for the next feature only when needed.
- No new API, public deployment, operational SQL, commits or pushes are authorized by this handoff. There is no verified Git commit SHA for this Excel update; report the local files and actual QA evidence instead.
