self.onmessage = function(msg) {
    if (msg.data.type !== 'solve') return;
    let result;
    try {
        result = solveStage(msg.data.stage, msg.data.payload);
    } catch (e) {
        result = { success: false, error: 'Solver crashed: ' + (e && e.message || e) };
    }
    if (result === undefined) {
        result = { success: false, error: 'Solver returned no result' };
    }
    self.postMessage({ type: 'complete', stage: msg.data.stage, result: result });
};

function shuffle(arr) {
    const a = arr.slice();
    for (let i = a.length - 1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i + 1));
        [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
}

function solveStage(stage, data) {
    const days = data.days;
    const periods = data.periods;
    const periodIds = periods.map(p => p.id);
    const rooms = data.rooms;
    const roomById = Object.fromEntries(rooms.map(r => [r.id, r]));
    const streamById = Object.fromEntries((data.streams || []).map(s => [s.id, s]));
    function streamDisplayName(streamId) {
        const s = streamById[streamId];
        return s ? `${s.grade || ''} ${s.name || ''}`.trim() : `Stream ${streamId}`;
    }

    const numPeriods = periodIds.length;
    const numDays = days.length;
    const totalSlots = numDays * numPeriods;
    const slotsCount = totalSlots;
    const numStreams = new Set(data.assignments.map(a => a.stream__id)).size || 1;
    const numStreamsTotal = (data.streams || []).length || 1;
    const periodIndexById = new Map(periods.map((p, i) => [p.id, i]));
    const dayIndexByDay = new Map(days.map((d, i) => [d, i]));
    const streamIndexById = new Map((data.streams || []).map((s, i) => [s.id, i]));

    function slotIndex(day, periodId) {
        return dayIndexByDay.get(day) * numPeriods + periodIndexById.get(periodId);
    }
    function teacherKey(tid, day, pid) { return Number(tid) * slotsCount + slotIndex(day, pid); }
    function streamKey(sid, day, pid) { return Number(sid) * slotsCount + slotIndex(day, pid); }
    function roomKey(rid, day, pid) { return Number(rid) * slotsCount + slotIndex(day, pid); }
    function assignmentKey(aid, day, pid) { return Number(aid) * slotsCount + slotIndex(day, pid); }
    function subjectDayKey(subjectId, streamIdx, dayIdx) {
        return ((Number(subjectId) * numStreamsTotal) + streamIdx) * numDays + dayIdx;
    }
    function doubleStreamDayKey(streamIdx, dayIdx) { return streamIdx * numDays + dayIdx; }
    function teacherDoubleDayKey(tid, dayIdx) { return Number(tid) * numDays + dayIdx; }
    function teacherDoubleStreamDayKey(tid, streamIdx, dayIdx) {
        return ((Number(tid) * numStreamsTotal) + streamIdx) * numDays + dayIdx;
    }
    function entityDayLoadKey(key) {
        const slotIdx = key % slotsCount;
        const dayIdx = Math.floor(slotIdx / numPeriods);
        const entityId = Math.floor(key / slotsCount);
        return entityId * numDays + dayIdx;
    }

    const forbidden = new Set((data.teacher_availability || [])
        .filter(a => periodIndexById.has(a.period_id))
        .map(a => teacherKey(a.teacher_id, a.day, a.period_id)));
    const subjectForbidden = new Set((data.subject_constraints || [])
        .filter(c => periodIndexById.has(c.period_id))
        .map(c => assignmentKey(c.assignment_id, c.day, c.period_id)));

    function scoreOption(ev, opt, state) {
        const isElective = ev.is_elective;
        const subjectId = isElective ? opt.subject.subject_id : ev.subject_id;
        const streamIdx = streamIndexById.get(ev.stream_id);
        const dayIdx = dayIndexByDay.get(opt.day);
        const teacherId = isElective ? opt.subject.teacher_id : ev.teacher_id;
        const subjectKey = subjectDayKey(subjectId, streamIdx, dayIdx);
        const subjectCount = state.subjectByStreamDay[subjectKey] || 0;

        let roomId = null;
        if (isElective) {
            roomId = ev.is_double
                ? (opt.subject.double_room_id || opt.subject.room_id)
                : (opt.subject.room_id || opt.subject.double_room_id);
        } else {
            roomId = opt.room_id;
        }
        const dayLoadKey = Number(roomId) * numDays + dayIdx;
        const roomLoad = roomId != null ? (state.roomDayLoad[dayLoadKey] || 0) : 0;
        const teacherLoad = state.teacherDayLoad[Number(teacherId) * numDays + dayIdx] || 0;
        const periodIdx = periodIndexById.get(opt.period_ids[0]) || 0;

        return [opt.doublePenalty || 0, subjectCount, roomLoad, teacherLoad, periodIdx];
    }
    const electiveEvents = (data.elective_groups || []).reduce((sum, eg) => {
        const numStreamsInGroup = (eg.stream_ids || []).length || 1;
        return sum + (eg.sessions_per_week || 0) * numStreamsInGroup + (eg.double_sessions_per_week || 0) * 2 * numStreamsInGroup;
    }, 0);
    const totalLessonEvents = data.assignments.reduce((sum, a) => sum + (a.lessons_per_week || 0), 0) + electiveEvents;
    const capacity = totalSlots * numStreams;
    const remedial = capacity < totalLessonEvents;
    const subjectDayLimit = remedial ? 99 : 2;

    // No hard wall-clock timeout; solver runs until a solution is found or the search limit is hit.

    const contiguous = [];
    for (let i = 0; i < numPeriods - 1; i++) {
        const p1 = periods[i];
        const p2 = periods[i + 1];
        if (p2.sequence === p1.sequence + 1 && p2.start_time === p1.end_time) {
            contiguous.push([p1.id, p2.id]);
        }
    }
    const singleGroups = periodIds.map(id => [id]);

    function roomValid(rid, studentCount, requiresLab) {
        const r = roomById[rid];
        return r && r.capacity >= studentCount && (!requiresLab || r.is_lab);
    }

    function getElectiveOptions(ev, state) {
        const options = [];
        const periodGroups = ev.is_double ? contiguous : singleGroups;
        const sid = ev.stream_ids[0];
        if (sid == null) return options;
        const streamIdx = streamIndexById.get(sid);

        for (const day of days) {
            const dayIdx = dayIndexByDay.get(day);
            for (const group of periodGroups) {
                let blocked = false;

                for (const pid of group) {
                    if (state.stream.has(streamKey(sid, day, pid))) {
                        blocked = true;
                        break;
                    }
                }
                if (blocked) continue;

                for (const subj of ev.subjects) {
                    const rid = ev.is_double ? (subj.double_room_id || subj.room_id) : (subj.room_id || subj.double_room_id);
                    if (rid == null) continue;
                    const r = roomById[rid];
                    if (!r) continue;
                    if (subj.requires_lab && !r.is_lab) continue;

                    const subjectKey = subjectDayKey(subj.subject_id, streamIdx, dayIdx);
                    if ((state.subjectByStreamDay[subjectKey] || 0) + group.length > subjectDayLimit) continue;

                    let teacherFree = true;
                    let roomFree = true;
                    for (const pid of group) {
                        if (forbidden.has(teacherKey(subj.teacher_id, day, pid)) ||
                            state.teacher.has(teacherKey(subj.teacher_id, day, pid))) {
                            teacherFree = false;
                            break;
                        }
                        if (state.room.has(roomKey(rid, day, pid))) {
                            roomFree = false;
                            break;
                        }
                    }

                    if (teacherFree && roomFree) {
                        const doublePenalty = ev.is_double ? (
                            ((state.teacherDoubleByStreamDay[teacherDoubleStreamDayKey(subj.teacher_id, streamIdx, dayIdx)] || 0) >= 1 ? 1 : 0) +
                            ((state.teacherDoubleByDay[teacherDoubleDayKey(subj.teacher_id, dayIdx)] || 0) >= 2 ? 10 : 0)
                        ) : 0;
                        options.push({ day, period_ids: group, subject: subj, doublePenalty });
                    }
                }
            }
        }
        return options;
    }

    function getOptions(ev, state) {
        if (ev.is_elective) return getElectiveOptions(ev, state);
        const options = [];
        const periodGroups = ev.is_double ? contiguous : singleGroups;
        const streamIdx = streamIndexById.get(ev.stream_id);

        for (const day of days) {
            const dayIdx = dayIndexByDay.get(day);
            for (const group of periodGroups) {
                let teacherFree = true;
                for (const pid of group) {
                    if (forbidden.has(teacherKey(ev.teacher_id, day, pid))) {
                        teacherFree = false;
                        break;
                    }
                }
                if (!teacherFree) continue;

                let subjectFree = true;
                for (const pid of group) {
                    if (subjectForbidden.has(assignmentKey(ev.assignment_id, day, pid))) {
                        subjectFree = false;
                        break;
                    }
                }
                if (!subjectFree) continue;

                let occupied = false;
                for (const pid of group) {
                    if (state.teacher.has(teacherKey(ev.teacher_id, day, pid)) ||
                        state.stream.has(streamKey(ev.stream_id, day, pid))) {
                        occupied = true;
                        break;
                    }
                }
                if (occupied) continue;

                const doubleKey = doubleStreamDayKey(streamIdx, dayIdx);
                if (ev.is_double && (state.doubleByStreamDay[doubleKey] || 0) >= 2) continue;

                const subjectKey = subjectDayKey(ev.subject_id, streamIdx, dayIdx);
                if ((state.subjectByStreamDay[subjectKey] || 0) + group.length > subjectDayLimit) continue;

                const doublePenalty = ev.is_double ? (
                    ((state.teacherDoubleByStreamDay[teacherDoubleStreamDayKey(ev.teacher_id, streamIdx, dayIdx)] || 0) >= 1 ? 1 : 0) +
                    ((state.teacherDoubleByDay[teacherDoubleDayKey(ev.teacher_id, dayIdx)] || 0) >= 2 ? 10 : 0)
                ) : 0;

                if (ev.needs_room_booking && ev.allowed_rooms.length) {
                    for (const rid of ev.allowed_rooms) {
                        let roomFree = true;
                        for (const pid of group) {
                            if (state.room.has(roomKey(rid, day, pid))) {
                                roomFree = false;
                                break;
                            }
                        }
                        if (roomFree) {
                            options.push({ day, period_ids: group, room_id: rid, doublePenalty });
                        }
                    }
                } else {
                    const roomId = ev.allowed_rooms.length ? ev.allowed_rooms[0] : null;
                    options.push({ day, period_ids: group, room_id: roomId, doublePenalty });
                }
            }
        }
        return options;
    }

    function revert(state, undo) {
        for (const entry of undo) {
            const t = entry[0];
            if (t === 't') {
                state.teacher.delete(entry[1]);
                const tdk = entityDayLoadKey(entry[1]);
                if (state.teacherDayLoad[tdk] > 1) {
                    state.teacherDayLoad[tdk]--;
                } else {
                    delete state.teacherDayLoad[tdk];
                }
            } else if (t === 's') {
                state.stream.delete(entry[1]);
            } else if (t === 'r') {
                state.room.delete(entry[1]);
                const rdk = entityDayLoadKey(entry[1]);
                if (state.roomDayLoad[rdk] > 1) {
                    state.roomDayLoad[rdk]--;
                } else {
                    delete state.roomDayLoad[rdk];
                }
            } else if (t === 'd') {
                if (entry[2] === undefined) {
                    delete state.doubleByStreamDay[entry[1]];
                } else {
                    state.doubleByStreamDay[entry[1]] = entry[2];
                }
            } else if (t === 'b') {
                if (entry[2] === undefined) {
                    delete state.subjectByStreamDay[entry[1]];
                } else {
                    state.subjectByStreamDay[entry[1]] = entry[2];
                }
            } else if (t === 'td') {
                if (entry[2] === undefined) {
                    delete state.teacherDoubleByDay[entry[1]];
                } else {
                    state.teacherDoubleByDay[entry[1]] = entry[2];
                }
            } else if (t === 'tsd') {
                if (entry[2] === undefined) {
                    delete state.teacherDoubleByStreamDay[entry[1]];
                } else {
                    state.teacherDoubleByStreamDay[entry[1]] = entry[2];
                }
            }
        }
    }

    function apply(state, ev, opt) {
        const undo = [];
        const dayIdx = dayIndexByDay.get(opt.day);
        if (ev.is_elective) {
            const sid = ev.stream_ids[0];
            const streamIdx = streamIndexById.get(sid);
            const subj = opt.subject;
            const rid = ev.is_double ? (subj.double_room_id || subj.room_id) : (subj.room_id || subj.double_room_id);
            const teacherId = subj.teacher_id;
            for (const pid of opt.period_ids) {
                const sKey = streamKey(sid, opt.day, pid);
                if (!state.stream.has(sKey)) {
                    state.stream.add(sKey);
                    undo.push(['s', sKey]);
                }
                const tKey = teacherKey(teacherId, opt.day, pid);
                if (!state.teacher.has(tKey)) {
                    state.teacher.add(tKey);
                    const tdk = entityDayLoadKey(tKey);
                    state.teacherDayLoad[tdk] = (state.teacherDayLoad[tdk] || 0) + 1;
                    undo.push(['t', tKey]);
                }
                if (rid != null) {
                    const rKey = roomKey(rid, opt.day, pid);
                    if (!state.room.has(rKey)) {
                        state.room.add(rKey);
                        const rdk = entityDayLoadKey(rKey);
                        state.roomDayLoad[rdk] = (state.roomDayLoad[rdk] || 0) + 1;
                        undo.push(['r', rKey]);
                    }
                }
            }
            const subjectKey = subjectDayKey(subj.subject_id, streamIdx, dayIdx);
            const prev = state.subjectByStreamDay[subjectKey];
            state.subjectByStreamDay[subjectKey] = (prev || 0) + opt.period_ids.length;
            undo.push(['b', subjectKey, prev]);

            if (ev.is_double) {
                const doubleKey = doubleStreamDayKey(streamIdx, dayIdx);
                const prevDouble = state.doubleByStreamDay[doubleKey];
                state.doubleByStreamDay[doubleKey] = (prevDouble || 0) + 1;
                undo.push(['d', doubleKey, prevDouble]);

                const tDayKey = teacherDoubleDayKey(teacherId, dayIdx);
                const prevTeacherDay = state.teacherDoubleByDay[tDayKey];
                state.teacherDoubleByDay[tDayKey] = (prevTeacherDay || 0) + 1;
                undo.push(['td', tDayKey, prevTeacherDay]);

                const teacherStreamDayKey = teacherDoubleStreamDayKey(teacherId, streamIdx, dayIdx);
                const prevTeacherStreamDay = state.teacherDoubleByStreamDay[teacherStreamDayKey];
                state.teacherDoubleByStreamDay[teacherStreamDayKey] = (prevTeacherStreamDay || 0) + 1;
                undo.push(['tsd', teacherStreamDayKey, prevTeacherStreamDay]);
            }
            return undo;
        }

        const streamIdx = streamIndexById.get(ev.stream_id);
        for (const pid of opt.period_ids) {
            const tKey = teacherKey(ev.teacher_id, opt.day, pid);
            if (!state.teacher.has(tKey)) {
                state.teacher.add(tKey);
                undo.push(['t', tKey]);
            }
            const sKey = streamKey(ev.stream_id, opt.day, pid);
            if (!state.stream.has(sKey)) {
                state.stream.add(sKey);
                undo.push(['s', sKey]);
            }
            if (ev.needs_room_booking && opt.room_id != null) {
                const rKey = roomKey(opt.room_id, opt.day, pid);
                if (!state.room.has(rKey)) {
                    state.room.add(rKey);
                    undo.push(['r', rKey]);
                }
            }
        }

        if (ev.is_double) {
            const doubleKey = doubleStreamDayKey(streamIdx, dayIdx);
            const prev = state.doubleByStreamDay[doubleKey];
            state.doubleByStreamDay[doubleKey] = (prev || 0) + 1;
            undo.push(['d', doubleKey, prev]);

            const tDayKey = teacherDoubleDayKey(ev.teacher_id, dayIdx);
            const prevTeacherDay = state.teacherDoubleByDay[tDayKey];
            state.teacherDoubleByDay[tDayKey] = (prevTeacherDay || 0) + 1;
            undo.push(['td', tDayKey, prevTeacherDay]);

            const teacherStreamDayKey = teacherDoubleStreamDayKey(ev.teacher_id, streamIdx, dayIdx);
            const prevTeacherStreamDay = state.teacherDoubleByStreamDay[teacherStreamDayKey];
            state.teacherDoubleByStreamDay[teacherStreamDayKey] = (prevTeacherStreamDay || 0) + 1;
            undo.push(['tsd', teacherStreamDayKey, prevTeacherStreamDay]);
        }

        const subjectKey = subjectDayKey(ev.subject_id, streamIdx, dayIdx);
        const prev = state.subjectByStreamDay[subjectKey];
        state.subjectByStreamDay[subjectKey] = (prev || 0) + opt.period_ids.length;
        undo.push(['b', subjectKey, prev]);

        return undo;
    }

    const labRooms = rooms.filter(r => r.is_lab && r.capacity > 0).map(r => r.id);
    let events = [];

    function pushSingleEvent(a) {
        const needsLab = a.subject__requires_lab;
        const allowedRooms = [];
        const preferredRoom = a.room__id || a.default_room_id;
        if (preferredRoom && roomValid(preferredRoom, a.student_count, needsLab)) {
            allowedRooms.push(preferredRoom);
        }
        if (needsLab) {
            for (const rid of labRooms) {
                if (roomValid(rid, a.student_count, true) && !allowedRooms.includes(rid)) {
                    allowedRooms.push(rid);
                }
            }
        }
        events.push({
            assignment_id: a.id,
            teacher_id: a.teacher__id,
            teacher_name: `${a.teacher__first_name || ''} ${a.teacher__last_name || ''}`.trim(),
            subject_id: a.subject__id,
            subject_name: a.subject__name,
            stream_id: a.stream__id,
            stream_name: streamDisplayName(a.stream__id),
            is_double: false,
            needs_room_booking: true,
            allowed_rooms: allowedRooms
        });
    }

    if (remedial) {
        for (const a of data.assignments) {
            pushSingleEvent(a);
        }
        const fillersNeeded = Math.max(0, capacity - events.length);
        for (let i = 0; i < fillersNeeded; i++) {
            const base = data.assignments[Math.floor(Math.random() * data.assignments.length)];
            pushSingleEvent(base);
        }
    } else {
        for (const a of data.assignments) {
            const needsLab = a.subject__requires_lab;
            const doubleCount = a.double_lessons_per_week;
            const singles = Math.max(0, a.lessons_per_week - a.double_lessons_per_week * 2);

            for (let i = 0; i < doubleCount; i++) {
                const instance = i + 1;
                const allowedRooms = [];
                const preferredRoom = (a.double_rooms && a.double_rooms[instance]) || a.double_room__id || a.room__id || a.default_room_id;

                if (preferredRoom && roomValid(preferredRoom, a.student_count, needsLab)) {
                    allowedRooms.push(preferredRoom);
                }

                if (needsLab) {
                    for (const rid of labRooms) {
                        if (roomValid(rid, a.student_count, true) && !allowedRooms.includes(rid)) {
                            allowedRooms.push(rid);
                        }
                    }
                }

                events.push({
                    assignment_id: a.id,
                    teacher_id: a.teacher__id,
                    teacher_name: `${a.teacher__first_name || ''} ${a.teacher__last_name || ''}`.trim(),
                    subject_id: a.subject__id,
                    subject_name: a.subject__name,
                    stream_id: a.stream__id,
                    stream_name: streamDisplayName(a.stream__id),
                    is_double: true,
                    needs_room_booking: true,
                    allowed_rooms: allowedRooms
                });
            }

            for (let i = 0; i < singles; i++) {
                pushSingleEvent(a);
            }
        }
    }

    if (data.elective_groups) {
        for (const eg of data.elective_groups) {
            const egSubjects = (eg.subjects || []).map(s => ({
                teacher_id: s.teacher_id,
                teacher_name: s.teacher_name || '',
                room_id: s.room_id,
                double_room_id: s.double_room_id,
                subject_id: s.subject_id,
                subject_name: s.subject_name,
                requires_lab: s.requires_lab,
            }));
            const streamIds = eg.stream_ids || [];
            for (let i = 0; i < (eg.double_sessions_per_week || 0); i++) {
                for (const sid of streamIds) {
                    events.push({
                        is_elective: true,
                        is_double: true,
                        elective_group_id: eg.id,
                        elective_group_name: eg.name,
                        stream_id: sid,
                        stream_ids: [sid],
                        stream_name: streamById[sid]?.name || `Stream ${sid}`,
                        subjects: egSubjects,
                    });
                }
            }
            const singleSessions = Math.max(0, (eg.sessions_per_week || 0) - (eg.double_sessions_per_week || 0));
            for (let i = 0; i < singleSessions; i++) {
                for (const sid of streamIds) {
                    events.push({
                        is_elective: true,
                        is_double: false,
                        elective_group_id: eg.id,
                        elective_group_name: eg.name,
                        stream_id: sid,
                        stream_ids: [sid],
                        stream_name: streamById[sid]?.name || `Stream ${sid}`,
                        subjects: egSubjects,
                    });
                }
            }
        }
    }

    function describeEvent(ev) {
        if (ev.is_elective) {
            return `Elective group ${ev.elective_group_name || 'Unknown'} in stream ${ev.stream_name || 'Unknown'}`;
        }
        return `${ev.subject_name || 'Unknown subject'} in ${ev.stream_name || 'Unknown stream'} (teacher: ${ev.teacher_name || 'Unknown'})`;
    }

    function diagnoseNoOptions(ev, state) {
        const electiveMsg = 'No elective subject can be scheduled. Check that at least one elective subject has a free teacher, an available room, and does not exceed the lab requirement.';
        if (ev.is_elective) {
            return { message: electiveMsg, total: 0, primary: 'Elective availability', counts: {}, breakdown: 'Check elective subject availability, rooms, and lab requirements.' };
        }
        const periodGroups = ev.is_double ? contiguous : singleGroups;
        const streamIdx = streamIndexById.get(ev.stream_id);
        const counts = { teacherForbidden: 0, teacherBooked: 0, streamBooked: 0, subjectConstraint: 0, doubleLimit: 0, subjectDay: 0, room: 0 };
        let total = 0;
        for (const day of days) {
            const dayIdx = dayIndexByDay.get(day);
            for (const group of periodGroups) {
                total++;
                let blocked = false;
                for (const pid of group) {
                    if (forbidden.has(teacherKey(ev.teacher_id, day, pid))) { counts.teacherForbidden++; blocked = true; break; }
                }
                if (blocked) continue;
                let subjectBlocked = false;
                for (const pid of group) {
                    if (subjectForbidden.has(assignmentKey(ev.assignment_id, day, pid))) { counts.subjectConstraint++; subjectBlocked = true; break; }
                }
                if (subjectBlocked) continue;
                let teacherOccupied = false;
                for (const pid of group) {
                    if (state.teacher.has(teacherKey(ev.teacher_id, day, pid))) { teacherOccupied = true; break; }
                }
                if (teacherOccupied) { counts.teacherBooked++; continue; }
                let streamOccupied = false;
                for (const pid of group) {
                    if (state.stream.has(streamKey(ev.stream_id, day, pid))) { streamOccupied = true; break; }
                }
                if (streamOccupied) { counts.streamBooked++; continue; }
                if (ev.is_double && (state.doubleByStreamDay[doubleStreamDayKey(streamIdx, dayIdx)] || 0) >= 2) { counts.doubleLimit++; continue; }
                const subjectKey = subjectDayKey(ev.subject_id, streamIdx, dayIdx);
                if ((state.subjectByStreamDay[subjectKey] || 0) + group.length > subjectDayLimit) { counts.subjectDay++; continue; }
                if (ev.needs_room_booking && ev.allowed_rooms.length) {
                    let anyRoom = false;
                    for (const rid of ev.allowed_rooms) {
                        let roomFree = true;
                        for (const pid of group) {
                            if (state.room.has(roomKey(rid, day, pid))) { roomFree = false; break; }
                        }
                        if (roomFree) { anyRoom = true; break; }
                    }
                    if (!anyRoom) { counts.room++; continue; }
                }
            }
        }
        const reasons = {
            teacherForbidden: 'the teacher is unavailable due to availability rules',
            teacherBooked: 'the teacher is already booked by other lessons',
            streamBooked: 'the stream already has another lesson at this time',
            subjectConstraint: 'the subject has constraints blocking these time slots',
            doubleLimit: 'the stream has already reached the limit of 2 double lessons for the day',
            subjectDay: `the subject would exceed the ${subjectDayLimit} lesson(s) per day limit`,
            room: 'all allowed rooms are already in use'
        };
        if (total === 0) {
            return { message: 'No possible time slots exist for the configured periods.', total: 0, primary: 'No slots', counts, breakdown: 'Add more periods or days to the selected period set.' };
        }
        const maxCount = Math.max(...Object.values(counts));
        const primary = Object.keys(counts).find(k => counts[k] === maxCount);
        const ranked = Object.entries(counts).sort((a, b) => b[1] - a[1]).filter(([_, v]) => v > 0);
        const breakdown = ranked.map(([k, v]) => `${reasons[k]}: ${v} slot group${v === 1 ? '' : 's'}`).join('; ');
        const message = `Checked ${total} possible day/period groups. Main block: ${reasons[primary]} (${maxCount} of ${total} groups). Adjust this first.`;
        return { message, total, primary: reasons[primary], counts, breakdown };
    }

    function greedySolve(evs) {
        const schedule = [];
        const state = {
            teacher: new Set(),
            stream: new Set(),
            room: new Set(),
            teacherDayLoad: {},
            roomDayLoad: {},
            doubleByStreamDay: {},
            subjectByStreamDay: {},
            teacherDoubleByDay: {},
            teacherDoubleByStreamDay: {}
        };

        const queue = evs.map(e => ({ ...e }));
        while (queue.length > 0) {
            let bestIdx = -1;
            let bestOptions = [];
            for (let i = 0; i < queue.length; i++) {
                const ev = queue[i];
                const options = getOptions(ev, state);
                if (options.length === 0) {
                    const diagnosis = diagnoseNoOptions(ev, state);
                    return { success: false, error: `Could not place ${describeEvent(ev)}. ${diagnosis.message}`, diagnostics: diagnosis };
                }
                if (bestIdx === -1 || options.length < bestOptions.length) {
                    bestIdx = i;
                    bestOptions = options;
                    if (options.length === 1) break;
                }
            }

            const ev = queue[bestIdx];
            queue.splice(bestIdx, 1);

            if (bestOptions.length > 1) {
                bestOptions.sort((a, b) => {
                    const sa = scoreOption(ev, a, state);
                    const sb = scoreOption(ev, b, state);
                    for (let i = 0; i < sa.length; i++) {
                        if (sa[i] !== sb[i]) return sa[i] - sb[i];
                    }
                    return 0;
                });
            }
            const best = bestOptions[0];

            apply(state, ev, best);
            if (ev.is_elective) {
                const subj = best.subject;
                const electiveRoom = ev.is_double
                    ? (subj.double_room_id || subj.room_id)
                    : (subj.room_id || subj.double_room_id);
                const sid = ev.stream_ids[0];
                schedule.push({
                    elective_group_id: ev.elective_group_id,
                    stream_id: sid,
                    subject_id: subj.subject_id,
                    day: best.day,
                    period_ids: best.period_ids,
                    room_id: electiveRoom
                });
            } else {
                schedule.push({
                    assignment_id: ev.assignment_id,
                    stream_id: ev.stream_id,
                    day: best.day,
                    period_ids: best.period_ids,
                    room_id: best.room_id
                });
            }
        }

        return { success: true, events: schedule };
    }

    function backtrack(unassigned, schedule, state) {
        if (unassigned.length === 0) {
            return { success: true, events: schedule };
        }

        callCount++;

        const progress = Math.min(95, Math.round((callCount / maxCalls) * 100));
        if (progress > lastProgress) {
            lastProgress = progress;
            postProgress(progress, attempts);
        }

        if (callCount > maxCalls) {
            return { success: false, error: 'Exceeded search limit' };
        }

        let bestIdx = -1;
        let bestOptions = null;
        let bestCount = Infinity;

        for (let i = 0; i < unassigned.length; i++) {
            const ev = unassigned[i];
            const options = getOptions(ev, state);
            if (options.length === 0) {
                const diagnosis = diagnoseNoOptions(ev, state);
                return { success: false, error: `Could not place ${describeEvent(ev)}. ${diagnosis.message}`, diagnostics: diagnosis };
            }
            if (options.length < bestCount) {
                bestCount = options.length;
                bestIdx = i;
                bestOptions = options;
                if (bestCount === 1) break;
            }
        }

        if (bestIdx === -1) return { success: false, error: 'No events left' };

        const lastIdx = unassigned.length - 1;
        const ev = unassigned[bestIdx];
        const moved = unassigned[lastIdx];
        unassigned[bestIdx] = moved;
        unassigned.pop();

        if (bestOptions.length > 1) {
            bestOptions.sort((a, b) => {
                const sa = scoreOption(ev, a, state);
                const sb = scoreOption(ev, b, state);
                for (let i = 0; i < sa.length; i++) {
                    if (sa[i] !== sb[i]) return sa[i] - sb[i];
                }
                return 0;
            });
        }

        for (const opt of bestOptions) {
            const undo = apply(state, ev, opt);

            let newEvents;
            if (ev.is_elective) {
                const subj = opt.subject;
                const electiveRoom = ev.is_double
                    ? (subj.double_room_id || subj.room_id)
                    : (subj.room_id || subj.double_room_id);
                const sid = ev.stream_ids[0];
                newEvents = [{
                    elective_group_id: ev.elective_group_id,
                    stream_id: sid,
                    subject_id: subj.subject_id,
                    day: opt.day,
                    period_ids: opt.period_ids,
                    room_id: electiveRoom
                }];
            } else {
                newEvents = [{
                    assignment_id: ev.assignment_id,
                    stream_id: ev.stream_id,
                    day: opt.day,
                    period_ids: opt.period_ids,
                    room_id: opt.room_id
                }];
            }

            const n = newEvents.length;
            schedule.push(...newEvents);

            const result = backtrack(unassigned, schedule, state);

            if (result.success) {
                return result;
            }

            schedule.length -= n;
            revert(state, undo);
        }

        unassigned.push(moved);
        unassigned[bestIdx] = ev;

        return { success: false, error: 'Backtrack' };
    }

    // If the timetable is over capacity, the greedy result is the best we can do here.
    if (remedial) {
        return greedySolve(shuffle(events));
    }

    const maxCalls = 2000000;
    let callCount = 0;
    let lastProgress = 0;
    let lastError = 'Could not find a feasible schedule. The constraints may be too tight for this solver.';
    let lastDiagnosis = null;
    const PROGRESS_POST_INTERVAL_MS = 150;
    let lastProgressPost = 0;

    function postProgress(percent, attempt) {
        const now = Date.now();
        if (now - lastProgressPost < PROGRESS_POST_INTERVAL_MS) return;
        lastProgressPost = now;
        self.postMessage({ type: 'progress', stage, percent, attempt });
    }

    let attempts = 0;

    while (true) {
        attempts++;
        postProgress(0, attempts);

        // Try a random greedy arrangement first; it is cheap and often succeeds.
        const greedyResult = greedySolve(shuffle(events));
        if (greedyResult.success) {
            return greedyResult;
        }

        callCount = 0;
        lastProgress = 0;
        const startState = {
            teacher: new Set(),
            stream: new Set(),
            room: new Set(),
            teacherDayLoad: {},
            roomDayLoad: {},
            doubleByStreamDay: {},
            subjectByStreamDay: {},
            teacherDoubleByDay: {},
            teacherDoubleByStreamDay: {}
        };
        const schedule = [];
        // Single global pass: MRV picks the most constrained event across ALL
        // streams, so a starved stream's lessons get placed first and teacher
        // conflicts get repaired by backtracking instead of discarding the attempt.
        const result = backtrack(shuffle(events.slice()), schedule, startState);
        if (result.success) {
            return { success: true, events: schedule };
        }
        lastError = result.error;
        lastDiagnosis = result.diagnostics || null;
    }

    if (lastError === 'Backtrack') {
        lastError = `Could not find a feasible timetable for ${stage} after trying every option. The constraints may be too tight; try adding more periods, reducing double lessons, or relaxing teacher/room constraints.`;
    }
    return { success: false, error: `Tried ${attempts} timetable ${attempts === 1 ? 'arrangement' : 'arrangements'}. ${lastError}`, diagnostics: lastDiagnosis };
}
