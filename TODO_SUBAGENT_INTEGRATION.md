# Todo and Subagent Display Integration

## Summary

Successfully integrated OMP-style todo and subagent display in bloodpi's TUI, mirroring the visual patterns from oh-my-pi's coding-agent package.

## Changes Implemented

### 1. Todo Card Rendering in Chat Flow (`hud.blood`)

**Improved `todo_card_lines()` function:**
- Added progress counts to the header: `☑ Todo N tasks X/Y` where X is closed tasks and Y is total
- Added per-phase progress: `Phase Name · closed/total`
- Untouched phases show only the title (no progress suffix)
- Touched phases show the full walking window with tasks

**Visual style:**
- Header shows overall progress when any tasks are closed
- Each phase displays its own completion status
- Tree structure with branch glyphs (├─, └─)
- Checkbox glyphs: ☑ (completed), ☐ (pending/in-progress/abandoned)

### 2. Subagent Card Rendering in Chat Flow (`hud.blood`)

**New `subagent_card_lines()` function:**
- Shows running, completed, and failed subagents
- Header: `Subagents · X running, Y total`
- Each agent row displays:
  - Status glyph: ⟳ (running), ✓ (completed), ✗ (failed)
  - Agent ID
  - Description or prompt preview (clipped to 50 chars)
- Tree structure with branch glyphs
- Shows up to 5 agents, with "… N more" for overflow

**New `hud_subagent_status_line()` function:**
- Formats a single subagent status for inline display
- Shows: `id (status): description` or `id (status) prompt_preview`

### 3. Task Tool Integration in TUI (`tui.blood`)

**Updated `render_pending_tool_box()`:**
- Task tool results now load subagent records from the tracker
- Displays subagent status cards instead of raw output
- Uses the new `subagent_card_lines()` function

**Updated `encode_flow_box()` call:**
- Task and todo cards show content in the body, not as separate output
- Prevents duplicate display of information

### 4. HUD Improvements (`hud.blood`)

**Todo HUD (`todo_hud_rows()`):**
- Improved spine fill calculation based on progress
- Spine rows use accent color (pen 1) when within the filled portion
- Unfilled portions use dim color (pen 2)
- Maintains original tail calculation for consistency

**Subagent HUD (`subagent_hud_rows()`):**
- Better tree structure with proper branch glyphs
- Shows agent ID, then description or prompt preview
- Clipped to 40 characters for readability
- Uses accent color for agents with descriptions, muted for others

## Files Modified

1. **`hud.blood`**:
   - Added `subagent_card_lines()` function
   - Added `hud_subagent_status_line()` function
   - Improved `todo_card_lines()` with progress counts
   - Improved `subagent_hud_rows()` with better formatting
   - Improved `todo_hud_rows()` with spine fill
   - Added tests for new functions

2. **`tui.blood`**:
   - Updated `render_pending_tool_box()` to handle task tool
   - Updated `encode_flow_box()` call to handle task output

## Test Results

All 1830 tests pass, including:
- Todo card rendering with progress counts
- Subagent card rendering with status indicators
- HUD todo band with spine fill
- HUD subagent band with tree structure

## Visual Comparison with OMP

The implementation mirrors OMP's design patterns:

**OMP Todo Card** (`packages/coding-agent/src/ui/tools/todo.tsx`):
- Checklist-style display with phases
- Walking window for collapsed view
- Progress counts in header

**OMP Task Card** (`packages/coding-agent/src/ui/tools/task.tsx`):
- Agent rows with status indicators
- Shows model, description, current tool
- Tree structure for nested agents

**OMP HUD** (`packages/coding-agent/src/ui/dock/todo.tsx`):
- Docked above composer
- Tree structure with spine
- Progress-based color fill

Bloodpi's implementation follows the same visual patterns while adapting to the blood language's constraints and the existing TUI architecture.

## Usage

The todo and subagent displays now appear automatically:

1. **Todo tool calls**: Show checklist card with phases and progress
2. **Task tool calls**: Show subagent status cards
3. **HUD bands**: Always visible above the status bar (when space permits)
   - Todo band: shows active phase and tasks
   - Subagent band: shows running agents (folds when < 18 terminal rows)

## Future Enhancements

Potential improvements for further parity with OMP:
1. Show current tool being executed by each subagent
2. Show model information for each agent
3. Nested agent support (child tasks)
4. Live preview of agent tool calls
5. Expandable/collapsible agent lists
6. Agent thread view (detailed agent history)
