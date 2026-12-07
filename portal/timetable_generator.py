import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction
from django.utils import timezone

from .models import (
    Availability,
    AvailabilityState,
    Day,
    LearningStage,
    Period,
    Room,
    StreamDefinition,
    Student,
    SubjectAssignment,
    TeacherAvailability,
    TimetableBatch,
    TimetableEntry,
    TimetableWeights,
)


def _effective_learning_stage(grade):
    """Return the learning stage a grade actually belongs to, based on its name and category."""
    if not grade:
        return LearningStage.PRIMARY
    name = (grade.name or '').strip()
    stage = None

    pp_match = re.match(r'^(pp|pre-primary)\s*(1|2)$', name, re.IGNORECASE)
    grade_match = re.match(r'^grade\s*(\d+)', name, re.IGNORECASE)
    form_match = re.match(r'^form\s*(\d+)', name, re.IGNORECASE)

    if pp_match:
        stage = LearningStage.KINDERGARTEN
    elif grade_match:
        number = int(grade_match.group(1))
        if 1 <= number <= 6:
            stage = LearningStage.PRIMARY
        elif 7 <= number <= 9:
            stage = LearningStage.JUNIOR_SCHOOL
        elif 10 <= number <= 12:
            stage = LearningStage.SENIOR_SCHOOL
    elif form_match:
        number = int(form_match.group(1))
        if 1 <= number <= 4:
            stage = LearningStage.SENIOR_SCHOOL

    if stage is None and grade.category:
        if grade.category.code == 'KINDERGARTEN':
            stage = LearningStage.KINDERGARTEN
        elif grade.category.code in ['LOWER_PRIMARY', 'UPPER_PRIMARY']:
            stage = LearningStage.PRIMARY
        elif grade.category.code == 'JSS':
            stage = LearningStage.JUNIOR_SCHOOL
        elif grade.category.code in ['SS_CBC', 'SS_844']:
            stage = LearningStage.SENIOR_SCHOOL

    if stage is None:
        stage = LearningStage.PRIMARY
    return stage

MAX_GENERATION_SECONDS = 25

# Penalty applied when a lesson lands on a cell marked Conditional.
CONDITIONAL_PENALTY = 30

DEFAULT_WEIGHTS = {
    'teacher_gap': 10,
    'same_subject_repetition': 20,
    'even_spread': 15,
}


@dataclass
class _Event:
    assignment: SubjectAssignment
    is_double: bool
    teacher_id: int = field(init=False)
    subject_id: int = field(init=False)
    stream_id: int = field(init=False)
    student_count: int = 0
    needs_room_booking: bool = False  # only lab/specialist lessons compete for a shared room
    allowed_rooms: list = field(default_factory=list)  # room indices
    allowed_starts: list = field(default_factory=list)  # period indices
    covers: dict = field(default_factory=dict)  # start_idx -> tuple of period indices covered
    starts_for_period: dict = field(default_factory=dict)  # period_idx -> list of start indices

    def __post_init__(self):
        self.teacher_id = self.assignment.teacher_id
        self.subject_id = self.assignment.subject_id
        self.stream_id = self.assignment.stream_id


def generate_timetable(school, academic_term, stream_ids=None, learning_stage=None):
    """
    CP-SAT based weekly timetable generator for a school.

    Generates one TimetableBatch per learning stage. When called without a stage,
    it partitions streams by their grade's learning stage and runs the solver
    for each stage separately using that stage's configured periods.
    """
    start = time.time()

    # Top-level call: partition by learning stage and generate per stage.
    if learning_stage is None:
        stream_qs = StreamDefinition.objects.filter(school=school).select_related('grade')
        if stream_ids:
            stream_qs = stream_qs.filter(id__in=stream_ids)
        stage_groups = {}
        for stream in stream_qs:
            stage = _effective_learning_stage(stream.grade)
            stage_groups.setdefault(stage, []).append(stream.id)
        if not stage_groups:
            return 0, ['No streams found for timetable generation.']

        stage_order = {'KINDERGARTEN': 0, 'PRIMARY': 1, 'JUNIOR_SCHOOL': 2, 'SENIOR_SCHOOL': 3}
        total_created = 0
        all_errors = []
        for stage, stage_stream_ids in sorted(stage_groups.items(), key=lambda x: stage_order.get(x[0], 99)):
            created, errors = generate_timetable(
                school, academic_term, stream_ids=stage_stream_ids, learning_stage=stage
            )
            total_created += created
            all_errors.extend(errors)
        return total_created, all_errors

    try:
        from ortools.sat.python import cp_model
    except ImportError as exc:
        return 0, [f"OR-Tools is not installed: {exc}"]

    # Load configuration for this learning stage
    periods_all = list(Period.objects.filter(school=school, is_break=False, learning_stage=learning_stage).order_by('sequence', 'start_time'))
    if not periods_all:
        return 0, ['No teaching periods are configured for this school. Add periods first.']
    num_periods = len(periods_all)

    rooms_all = list(Room.objects.filter(school=school))
    if not rooms_all:
        return 0, ['No rooms are configured for this school. Add rooms first.']
    room_index = {room.id: idx for idx, room in enumerate(rooms_all)}
    room_by_name = {room.name: room for room in rooms_all}
    lab_room_indices = [room_index[r.id] for r in rooms_all if r.is_lab]

    assignments_query = SubjectAssignment.objects.filter(school=school)
    if stream_ids:
        assignments_query = assignments_query.filter(stream_id__in=stream_ids)
    assignments = list(assignments_query.select_related('teacher', 'subject', 'stream__grade', 'room'))
    if not assignments:
        return 0, ['No subject-teacher-stream assignments found for the selected streams.']

    # Stream student counts for room capacity
    stream_student_count = {}
    involved_stream_ids = {a.stream_id for a in assignments}
    for stream_id in involved_stream_ids:
        stream_student_count[stream_id] = Student.objects.filter(
            school=school, stream_id=stream_id, is_alumni=False, is_removed=False
        ).count()

    # Validate assignments and build events
    events = []
    validation_errors = []
    for assignment in assignments:
        try:
            assignment.full_clean()
        except Exception as exc:
            validation_errors.append(f'{assignment}: {exc}')
            continue

        double = assignment.double_lessons_per_week
        lessons = assignment.lessons_per_week
        singles = lessons - (2 * double)
        if singles < 0:
            validation_errors.append(
                f'{assignment}: double lessons per week exceed half of total lessons.'
            )
            continue

        student_count = stream_student_count.get(assignment.stream_id, 0)
        for _ in range(double):
            events.append(_Event(assignment, is_double=True, student_count=student_count))
        for _ in range(singles):
            events.append(_Event(assignment, is_double=False, student_count=student_count))

    if validation_errors:
        return 0, validation_errors

    # Build contiguous-period map for double lessons
    is_contiguous = {}
    for i in range(num_periods - 1):
        p1 = periods_all[i]
        p2 = periods_all[i + 1]
        is_contiguous[i] = (
            p2.sequence == p1.sequence + 1 and p2.start_time == p1.end_time
        )

    days = [choice[0] for choice in Day.choices]
    num_days = len(days)

    # Per-event allowed starts, room sets and coverage helpers
    for ev in events:
        if ev.is_double:
            ev.allowed_starts = [i for i in range(num_periods - 1) if is_contiguous.get(i, False)]
        else:
            ev.allowed_starts = list(range(num_periods))

        if not ev.allowed_starts:
            return 0, [f'{ev.assignment}: no valid period(s) for this lesson type.']

        for s in ev.allowed_starts:
            covered = [s]
            if ev.is_double:
                covered.append(s + 1)
            ev.covers[s] = tuple(covered)
            for p in covered:
                ev.starts_for_period.setdefault(p, []).append(s)

        # Every event books a specific room (from the SubjectAssignment, falling back to
        # the stream's default room). Lab subjects prefer a lab room unless the assignment
        # already specifies a lab.
        subject = ev.assignment.subject

        if subject.requires_lab:
            room_id = None
            if ev.assignment.room_id and ev.assignment.room.is_lab:
                room_id = ev.assignment.room_id
            if not room_id and lab_room_indices:
                room_id = rooms_all[lab_room_indices[0]].id
            if not room_id:
                return 0, [f'{subject.name} requires a lab room but none exist.']
            ev.allowed_rooms = [room_index[room_id]]
        else:
            room_id = ev.assignment.room_id
            if room_id not in room_index:
                stream_room_name = f"{ev.assignment.stream.grade.name} {ev.assignment.stream.name}"
                fallback_room = room_by_name.get(stream_room_name) or room_by_name.get(ev.assignment.stream.grade.name) or rooms_all[0]
                room_id = fallback_room.id
            ev.allowed_rooms = [room_index[room_id]]

        ev.needs_room_booking = True

    # Teacher availability as forbidden (teacher_id, day, period_id) triples.
    # Legacy TeacherAvailability rows and selection-mode Availability cells are
    # merged; only NOT_AVAILABLE states are hard blocks — CONDITIONAL becomes a
    # soft penalty below.
    forbidden = set(
        TeacherAvailability.objects.filter(
            school=school, state=AvailabilityState.NOT_AVAILABLE,
        ).values_list('teacher_id', 'day', 'period_id')
    )
    conditional = set(
        TeacherAvailability.objects.filter(
            school=school, state=AvailabilityState.CONDITIONAL,
        ).values_list('teacher_id', 'day', 'period_id')
    )

    # Selection-mode grid cells (teacher / stream / subject)
    stream_forbidden = set()
    subject_forbidden = set()
    stream_conditional = set()
    subject_conditional = set()
    for av in Availability.objects.filter(school=school):
        if av.entity_type == Availability.EntityType.TEACHER and av.teacher_id:
            if av.state == AvailabilityState.NOT_AVAILABLE:
                forbidden.add((av.teacher_id, av.day, av.period_id))
            elif av.state == AvailabilityState.CONDITIONAL:
                conditional.add((av.teacher_id, av.day, av.period_id))
        elif av.entity_type == Availability.EntityType.STREAM and av.stream_id:
            if av.state == AvailabilityState.NOT_AVAILABLE:
                stream_forbidden.add((av.stream_id, av.day, av.period_id))
            elif av.state == AvailabilityState.CONDITIONAL:
                stream_conditional.add((av.stream_id, av.day, av.period_id))
        elif av.entity_type == Availability.EntityType.SUBJECT and av.subject_id:
            key = (av.stream_id, av.subject_id, av.day, av.period_id)
            if av.state == AvailabilityState.NOT_AVAILABLE:
                subject_forbidden.add(key)
            elif av.state == AvailabilityState.CONDITIONAL:
                subject_conditional.add(key)

    # Add existing timetable entries from other learning stages as forbidden time slots
    existing = TimetableEntry.objects.filter(
        school=school,
        batch__academic_term=academic_term,
    ).exclude(batch__learning_stage=learning_stage).select_related('assignment__teacher', 'period')
    for entry in existing:
        teacher_id = entry.assignment.teacher_id
        start = entry.period.start_time
        end = entry.period.end_time
        for p in periods_all:
            if p.start_time == start and p.end_time == end:
                forbidden.add((teacher_id, entry.day, p.id))

    # Pre-check: no teacher can be assigned more lesson events than free periods
    forbidden_by_teacher = defaultdict(set)
    for t, d, p in forbidden:
        forbidden_by_teacher[t].add((d, p))

    total_events = len(events)
    teacher_events = defaultdict(int)
    stream_events = defaultdict(int)
    for ev in events:
        teacher_events[ev.teacher_id] += 1
        stream_events[ev.stream_id] += 1

    capacity_errors = []
    total_slots = num_days * num_periods

    for t, count in teacher_events.items():
        allowed = total_slots - len(forbidden_by_teacher.get(t, set()))
        if count > allowed:
            teacher = next((a.teacher for a in assignments if a.teacher_id == t), None)
            name = f"{teacher.first_name} {teacher.last_name}" if teacher else f"Teacher {t}"
            capacity_errors.append(
                f"{name} is assigned {count} lesson slots in this stage but only {allowed} free period(s) are available. "
                f"They cannot be allocated without a collision."
            )

    for stream_id, count in stream_events.items():
        if count > total_slots:
            stream = next((a.stream for a in assignments if a.stream_id == stream_id), None)
            name = f"{stream.grade.name} {stream.name}" if stream else f"Stream {stream_id}"
            capacity_errors.append(
                f"{name} has {count} lesson slots to fit into {total_slots} available period(s) per week. "
                f"Reduce lessons or add more teaching periods."
            )

    if capacity_errors:
        return 0, capacity_errors

    # Determine allowed (day, start) pairs per event, pruning unavailable slots
    allowed_triples = []  # (event_idx, day_idx, start_idx)
    conditional_triples = set()  # allowed but penalised (soft preference)
    event_day_starts = defaultdict(list)
    for e_idx, ev in enumerate(events):
        for d_idx, day in enumerate(days):
            for s in ev.allowed_starts:
                ok = True
                penalised = False
                for p in ev.covers[s]:
                    period_id = periods_all[p].id
                    if ((ev.teacher_id, day, period_id) in forbidden
                            or (ev.stream_id, day, period_id) in stream_forbidden
                            or (ev.stream_id, ev.subject_id, day, period_id) in subject_forbidden
                            or (None, ev.subject_id, day, period_id) in subject_forbidden):
                        ok = False
                        break
                    if ((ev.teacher_id, day, period_id) in conditional
                            or (ev.stream_id, day, period_id) in stream_conditional
                            or (ev.stream_id, ev.subject_id, day, period_id) in subject_conditional
                            or (None, ev.subject_id, day, period_id) in subject_conditional):
                        penalised = True
                if ok:
                    allowed_triples.append((e_idx, d_idx, s))
                    event_day_starts[e_idx, d_idx].append(s)
                    if penalised:
                        conditional_triples.add((e_idx, d_idx, s))
        if not any((e_idx, d) in event_day_starts for d in range(num_days)):
            return 0, [f'{ev.assignment}: teacher unavailable on all days.']

    # Load weights (fall back to defaults if no object exists yet)
    weights_obj = TimetableWeights.objects.filter(school=school).first()
    if weights_obj:
        weights = {
            'teacher_gap': weights_obj.teacher_gap_weight,
            'same_subject_repetition': weights_obj.same_subject_repetition_weight,
            'even_spread': weights_obj.even_spread_weight,
        }
    else:
        weights = DEFAULT_WEIGHTS.copy()

    # Build CP-SAT model
    model = cp_model.CpModel()

    # Decision variables: event starts at (day, start_period)
    x = {}
    for e_idx, d_idx, s in allowed_triples:
        x[(e_idx, d_idx, s)] = model.NewBoolVar(f'x_{e_idx}_{d_idx}_{s}')

    # Room assignment variables (lab-requiring events only - ordinary lessons stay in
    # the stream's own classroom and never compete for a bookable room)
    use_room = {}
    for e_idx, ev in enumerate(events):
        if not ev.needs_room_booking:
            continue
        for r in ev.allowed_rooms:
            use_room[(e_idx, r)] = model.NewBoolVar(f'use_room_{e_idx}_{r}')

    # Event occupancy per (day, period)
    event_occupied = {}
    for e_idx, ev in enumerate(events):
        for d_idx in range(num_days):
            for p_idx in range(num_periods):
                event_occupied[(e_idx, d_idx, p_idx)] = model.NewBoolVar(f'occ_{e_idx}_{d_idx}_{p_idx}')

    # Link occupancy to start variables
    for e_idx, ev in enumerate(events):
        for d_idx in range(num_days):
            for p_idx in range(num_periods):
                starts = ev.starts_for_period.get(p_idx, [])
                if not starts:
                    model.Add(event_occupied[(e_idx, d_idx, p_idx)] == 0)
                    continue
                relevant = [x[(e_idx, d_idx, s)] for s in starts if (e_idx, d_idx, s) in x]
                if not relevant:
                    model.Add(event_occupied[(e_idx, d_idx, p_idx)] == 0)
                else:
                    # Occupancy equals the (at most one) covering start
                    model.Add(event_occupied[(e_idx, d_idx, p_idx)] == sum(relevant))

    # Each event starts exactly once
    for e_idx, ev in enumerate(events):
        model.Add(sum(x[(e_idx, d_idx, s)] for d_idx in range(num_days) for s in ev.allowed_starts if (e_idx, d_idx, s) in x) == 1)

    # Each lab-requiring event gets exactly one lab room
    for e_idx, ev in enumerate(events):
        if not ev.needs_room_booking:
            continue
        model.Add(sum(use_room[(e_idx, r)] for r in ev.allowed_rooms) == 1)

    # Room occupancy variables and constraints (lab-requiring events only)
    room_occupied = {}
    for e_idx, ev in enumerate(events):
        if not ev.needs_room_booking:
            continue
        for r in ev.allowed_rooms:
            for d_idx in range(num_days):
                for p_idx in range(num_periods):
                    room_occupied[(e_idx, r, d_idx, p_idx)] = model.NewBoolVar(f'rocc_{e_idx}_{r}_{d_idx}_{p_idx}')
                    # room_occupied <=> use_room AND event_occupied
                    model.Add(room_occupied[(e_idx, r, d_idx, p_idx)] <= use_room[(e_idx, r)])
                    model.Add(room_occupied[(e_idx, r, d_idx, p_idx)] <= event_occupied[(e_idx, d_idx, p_idx)])
                    model.Add(
                        room_occupied[(e_idx, r, d_idx, p_idx)]
                        >= use_room[(e_idx, r)] + event_occupied[(e_idx, d_idx, p_idx)] - 1
                    )

    for r in range(len(rooms_all)):
        for d_idx in range(num_days):
            for p_idx in range(num_periods):
                relevant = [
                    room_occupied[(e_idx, r, d_idx, p_idx)]
                    for e_idx, ev in enumerate(events)
                    if r in ev.allowed_rooms
                ]
                if relevant:
                    model.Add(sum(relevant) <= 1)

    # Stream occupancy hard constraints
    events_by_stream = defaultdict(list)
    stream_subject_events = defaultdict(list)
    for e_idx, ev in enumerate(events):
        events_by_stream[ev.stream_id].append(e_idx)
        stream_subject_events[(ev.stream_id, ev.subject_id)].append(e_idx)

    for stream_id, e_idxs in events_by_stream.items():
        for d_idx in range(num_days):
            for p_idx in range(num_periods):
                model.Add(sum(event_occupied[(e_idx, d_idx, p_idx)] for e_idx in e_idxs) <= 1)

    # Teacher occupancy hard constraints
    events_by_teacher = defaultdict(list)
    for e_idx, ev in enumerate(events):
        events_by_teacher[ev.teacher_id].append(e_idx)

    for teacher_id, e_idxs in events_by_teacher.items():
        for d_idx in range(num_days):
            for p_idx in range(num_periods):
                model.Add(sum(event_occupied[(e_idx, d_idx, p_idx)] for e_idx in e_idxs) <= 1)

    # Hard constraint: a stream cannot have more than 2 double lessons in a day
    for stream_id, e_idxs in events_by_stream.items():
        double_event_idxs = [e for e in e_idxs if events[e].is_double]
        for d_idx in range(num_days):
            model.Add(
                sum(
                    x[(e_idx, d_idx, s)]
                    for e_idx in double_event_idxs
                    for s in events[e_idx].allowed_starts
                    if (e_idx, d_idx, s) in x
                ) <= 2
            )

    # Hard constraint: a subject cannot appear in the same stream more than
    # `max_per_day` times a day (defaults to 2 per assignment).
    for (stream_id, subject_id), e_idxs in stream_subject_events.items():
        cap = min(events[e].assignment.max_per_day or 2 for e in e_idxs)
        for d_idx in range(num_days):
            model.Add(
                sum(
                    event_occupied[(e_idx, d_idx, p_idx)]
                    for e_idx in e_idxs
                    for p_idx in range(num_periods)
                ) <= cap
            )

    # Soft constraint 1: teacher gaps
    penalty_terms = []
    for teacher_id, e_idxs in events_by_teacher.items():
        for d_idx in range(num_days):
            teaches = {}
            # First create all teaches variables
            for p_idx in range(num_periods):
                teaches[p_idx] = model.NewIntVar(0, len(e_idxs), f'teaches_{teacher_id}_{d_idx}_{p_idx}')
                model.Add(teaches[p_idx] == sum(event_occupied[(e_idx, d_idx, p_idx)] for e_idx in e_idxs))

            # Then compute gaps using complete teaches dict
            for p_idx in range(num_periods):
                before_expr = sum(teaches[pp] for pp in range(p_idx))
                after_expr = sum(teaches[pp] for pp in range(p_idx + 1, num_periods))
                cum_before = model.NewIntVar(0, num_periods, f'cb_{teacher_id}_{d_idx}_{p_idx}')
                cum_after = model.NewIntVar(0, num_periods, f'ca_{teacher_id}_{d_idx}_{p_idx}')
                model.Add(cum_before == before_expr)
                model.Add(cum_after == after_expr)

                has_before = model.NewBoolVar(f'hb_{teacher_id}_{d_idx}_{p_idx}')
                has_after = model.NewBoolVar(f'ha_{teacher_id}_{d_idx}_{p_idx}')
                # has_before <=> cum_before > 0
                model.Add(has_before <= cum_before)
                model.Add(cum_before <= num_periods * has_before)
                # has_after <=> cum_after > 0
                model.Add(has_after <= cum_after)
                model.Add(cum_after <= num_periods * has_after)

                gap = model.NewBoolVar(f'gap_{teacher_id}_{d_idx}_{p_idx}')
                model.Add(gap + teaches[p_idx] <= 1)
                model.Add(gap <= has_before)
                model.Add(gap <= has_after)
                model.Add(
                    gap - has_before - has_after + teaches[p_idx] >= -1
                )
                penalty_terms.append(weights['teacher_gap'] * gap)

    # Soft constraint 2 & 3: same-subject repetition and even day spread
    for (stream_id, subject_id), e_idxs in stream_subject_events.items():
        total = len(e_idxs)
        day_counts = {}
        for d_idx in range(num_days):
            day_counts[d_idx] = model.NewIntVar(0, total, f'daycount_{stream_id}_{subject_id}_{d_idx}')
            model.Add(
                day_counts[d_idx]
                == sum(
                    x[(e_idx, d_idx, s)]
                    for e_idx in e_idxs
                    for s in events[e_idx].allowed_starts
                    if (e_idx, d_idx, s) in x
                )
            )

        # Repetition penalty per (stream, subject, day)
        for d_idx in range(num_days):
            repetitions = model.NewIntVar(0, total, f'rep_{stream_id}_{subject_id}_{d_idx}')
            model.Add(repetitions >= day_counts[d_idx] - 1)
            penalty_terms.append(weights['same_subject_repetition'] * repetitions)

        # Even spread: max(day_counts) - min(day_counts) — only for subjects
        # flagged to spread across the week.
        first_assignment = events[e_idxs[0]].assignment
        if first_assignment.spread_across_week:
            max_count = model.NewIntVar(0, total, f'maxc_{stream_id}_{subject_id}')
            min_count = model.NewIntVar(0, total, f'minc_{stream_id}_{subject_id}')
            for d_idx in range(num_days):
                model.Add(max_count >= day_counts[d_idx])
                model.Add(min_count <= day_counts[d_idx])
            penalty_terms.append(weights['even_spread'] * (max_count - min_count))

    # Soft constraint 4: avoid Conditional availability cells (selection mode)
    for (e_idx, d_idx, s) in conditional_triples:
        if (e_idx, d_idx, s) in x:
            penalty_terms.append(CONDITIONAL_PENALTY * x[(e_idx, d_idx, s)])

    # Objective
    model.Minimize(sum(penalty_terms))

    # Solve
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(
        1, MAX_GENERATION_SECONDS - (time.time() - start)
    )
    if hasattr(solver.parameters, 'num_search_workers'):
        solver.parameters.num_search_workers = 8

    status = solver.Solve(model)

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status == cp_model.INFEASIBLE:
            suggestions = [
                'The solver could not find a feasible schedule.',
                'Common causes: too many lessons allocated, too many double lessons, not enough teaching periods, missing lab rooms, teacher availability too restrictive, or a single teacher assigned to multiple streams at the same time.',
                f'This stage has {len(events)} lesson events, {num_periods} teaching periods per day, {num_days} days, and {len(rooms_all)} room(s).',
                'Try reducing lesson counts in Time Allocations, lowering double lessons, adding more periods or rooms, or relaxing teacher availability.'
            ]
            return 0, suggestions
        return 0, ['Timetable generation timed out before a feasible solution was found.']

    # Persist solution
    with transaction.atomic():
        if stream_ids:
            # Partial update: keep the existing batch for this stage but replace entries for selected streams
            try:
                batch = TimetableBatch.objects.get(
                    school=school, academic_term=academic_term, learning_stage=learning_stage
                )
                TimetableEntry.objects.filter(batch=batch, stream_id__in=stream_ids).delete()
            except TimetableBatch.DoesNotExist:
                batch = TimetableBatch.objects.create(
                    school=school,
                    academic_term=academic_term,
                    learning_stage=learning_stage,
                    status=TimetableBatch.Status.DRAFT,
                )
        else:
            TimetableBatch.objects.filter(
                school=school, academic_term=academic_term, learning_stage=learning_stage
            ).delete()
            batch = TimetableBatch.objects.create(
                school=school,
                academic_term=academic_term,
                learning_stage=learning_stage,
                status=TimetableBatch.Status.DRAFT,
            )

        created_count = 0
        for e_idx, ev in enumerate(events):
            assigned_day = assigned_start = assigned_room_idx = None
            for d_idx, day in enumerate(days):
                for s in ev.allowed_starts:
                    if (e_idx, d_idx, s) in x and solver.Value(x[(e_idx, d_idx, s)]):
                        assigned_day = day
                        assigned_start = s
                        break
                if assigned_day is not None:
                    break

            if ev.needs_room_booking:
                for r in ev.allowed_rooms:
                    if solver.Value(use_room[(e_idx, r)]):
                        assigned_room_idx = r
                        break
                if assigned_room_idx is None:
                    transaction.set_rollback(True)
                    return 0, ['Solver returned an incomplete solution.']

            if assigned_day is None:
                transaction.set_rollback(True)
                return 0, ['Solver returned an incomplete solution.']

            room = rooms_all[assigned_room_idx] if assigned_room_idx is not None else None
            covered = ev.covers[assigned_start]
            first_entry = None
            for i, p_idx in enumerate(covered):
                entry = TimetableEntry.objects.create(
                    school=school,
                    batch=batch,
                    day=assigned_day,
                    period=periods_all[p_idx],
                    stream=ev.assignment.stream,
                    assignment=ev.assignment,
                    room=room,
                    is_double_partner_of=None,
                )
                if i == 0:
                    first_entry = entry
                else:
                    entry.is_double_partner_of = first_entry
                    entry.save()
                created_count += 1

        batch.generated_at = timezone.now()
        batch.status = TimetableBatch.Status.DRAFT
        batch.published_at = None
        batch.save()

    return created_count, []
