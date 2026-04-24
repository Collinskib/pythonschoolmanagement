from . import views
from django.urls import include, path

from .views import (
    CustomLoginView,
    CustomLogoutView,
    GradeDefinitionCRUD,
    StreamCRUD,
    AssessmentCRUD,
    add_assessment,
    add_grade_definition_view,
    add_grade_stream,
    add_stream_view,
    add_student_modal_view,
    add_student_view,
    add_teacher_modal_view,
    add_teacher_view,
    bulk_upload_modal_view,
    bulk_upload_students,
    configure_school_structure,
    dashboard_section_view,
    dashboard_view,
    delete_assessment,
    delete_grade_definition_view,
    delete_stream_view,
    download_student_template,
    edit_school_modal,
    edit_teacher_view,
    enter_marks_modal,
    get_streams_by_grade,
    get_streams_for_grade,
    grade_cell_view,
    grade_count_fragment,
    grade_edit_view,
    grade_streams_modal,
    manage_assessments_modal,
    manage_grades_modal_view,
    remove_grade_stream,
    save_grade_inline,
    setup_school_modal_view,
    setup_school_view,
    sync_streams_to_all_grades,
    update_grade,
    update_school,
    update_stream_mode,
    update_student,
    update_teacher_view,
    view_students_modal,
)

app_name = 'portal'

urlpatterns = [
    path('marks/manage/', views.enter_marks_view, name='enter_marks_manage'),
    # Auth
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', CustomLogoutView.as_view(), name='logout'),

    # Dashboard
    path('dashboard/', dashboard_view, name='dashboard'),
    path('dashboard/section/<str:section>/', dashboard_section_view, name='dashboard_section'),

    # API endpoints
    path('api/streams/', get_streams_by_grade, name='get_streams_by_grade'),
    path('api/grade-streams/', get_streams_for_grade, name='get_streams_for_grade'),

    # Onboarding
    path('setup/school/modal/', setup_school_modal_view, name='setup_school_modal'),
    path('setup/school/', setup_school_view, name='setup_school'),

    # Students
    path('students/add/modal/', add_student_modal_view, name='add_student_modal'),
    path('students/add/', add_student_view, name='add_student'),
    path('students/bulk-upload/', bulk_upload_students, name='bulk_upload_students'),
    path('students/bulk-upload-modal/', bulk_upload_modal_view, name='bulk_upload_modal'),
    path('students/download-template/', download_student_template, name='download_student_template'),
    path('students/view-modal/', view_students_modal, name='view_students_modal'),
    path('students/<int:student_id>/edit/', update_student, name='edit_student'),
    path('students/<int:student_id>/update/', update_student, name='update_student'),

    # Teachers
    path('teachers/add/modal/', add_teacher_modal_view, name='add_teacher_modal'),
    path('teachers/add/', add_teacher_view, name='add_teacher'),
    path('teachers/<int:teacher_id>/edit/', edit_teacher_view, name='edit_teacher'),
    path('teachers/<int:teacher_id>/update/', update_teacher_view, name='update_teacher'),

    # Grades (inline editing)
    path('grades/<int:grade_id>/', grade_cell_view, name='grade_cell'),
    path('grades/<int:grade_id>/edit/', grade_edit_view, name='grade_edit'),
    path('grades/<int:grade_id>/update/', update_grade, name='update_grade'),

    # School editing
    path('dashboard/edit-school/modal/', edit_school_modal, name='edit_school_modal'),
    path('dashboard/update-school/', update_school, name='update_school'),

    # Manage Grades & Streams
    path('dashboard/manage-grades/modal/', manage_grades_modal_view, name='manage_grades_modal'),
    path('dashboard/manage-grades/add/', add_grade_definition_view, name='add_grade_definition'),
    path('dashboard/manage-grades/<int:grade_id>/delete/', delete_grade_definition_view, name='delete_grade_definition'),
    path('dashboard/grade-count/', grade_count_fragment, name='grade_count_fragment'),
    path('dashboard/manage-streams/add/', add_stream_view, name='add_stream'),
    path('dashboard/manage-streams/<int:stream_id>/delete/', delete_stream_view, name='delete_stream'),

    # Grade–Stream management
    path('grades/<int:grade_id>/streams/modal/', grade_streams_modal, name='grade_streams_modal'),
    path('grades/<int:grade_id>/streams/add/', add_grade_stream, name='add_grade_stream'),
    path('grades/<int:grade_id>/streams/<int:stream_id>/remove/', remove_grade_stream, name='remove_grade_stream'),
    path('school/stream-mode/update/', update_stream_mode, name='update_stream_mode'),
    path('school/streams/sync/', sync_streams_to_all_grades, name='sync_streams_to_all_grades'),
    path('school/configure-structure/', configure_school_structure, name='configure_school_structure'),

    # Marks
    path('marks/entry/', enter_marks_modal, name='enter_marks_modal'),
    path('marks/save/', save_grade_inline, name='save_grade_inline'),

    # Assessments
    path('assessments/modal/', manage_assessments_modal, name='manage_assessments_modal'),
    path('assessments/add/', add_assessment, name='add_assessment'),
    path('assessments/<int:assessment_id>/delete/', delete_assessment, name='delete_assessment'),
    path('marks/manage/', views.enter_marks_view, name='enter_marks_manage'),
    path('teachers/add/modal/', views.add_teacher_modal_view, name='add_teacher_modal_view'),
    path('grades/manage/modal/', views.manage_grades_modal_view, name='manage_grades_modal_view'),
    path('teachers/add/modal/', views.add_teacher_modal_view, name='add_teacher_modal_view'),
    path('students/view/modal/', view_students_modal, name='view_students_modal'),
    path('students/bulk-upload/modal/', bulk_upload_modal_view, name='bulk_upload_modal_view'),
    path('students/add/modal/', views.add_student_modal_view, name='add_student_modal_view'),
    
    # Ensure these are correctly named and present
    path('teachers/add/modal/', add_teacher_modal_view, name='add_teacher_modal_view'),
    path('grades/manage/modal/', manage_grades_modal_view, name='manage_grades_modal_view'),

    # Neapolitan CRUD routes
    path('grades/', include(GradeDefinitionCRUD.get_urls())),
    path('streams/', include(StreamCRUD.get_urls())),
    path('assessments/', include(AssessmentCRUD.get_urls())),
]
