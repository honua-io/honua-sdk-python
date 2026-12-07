from honua_sdk.grpc._generated.geospatial.v1 import common_pb2 as _common_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf.internal import enum_type_wrapper as _enum_type_wrapper
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class RelationshipCardinality(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RELATIONSHIP_CARDINALITY_UNSPECIFIED: _ClassVar[RelationshipCardinality]
    RELATIONSHIP_CARDINALITY_ONE_TO_ONE: _ClassVar[RelationshipCardinality]
    RELATIONSHIP_CARDINALITY_ONE_TO_MANY: _ClassVar[RelationshipCardinality]
    RELATIONSHIP_CARDINALITY_MANY_TO_MANY: _ClassVar[RelationshipCardinality]

class RelationshipRole(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    RELATIONSHIP_ROLE_UNSPECIFIED: _ClassVar[RelationshipRole]
    RELATIONSHIP_ROLE_ORIGIN: _ClassVar[RelationshipRole]
    RELATIONSHIP_ROLE_DESTINATION: _ClassVar[RelationshipRole]

class TimeIntervalUnit(int, metaclass=_enum_type_wrapper.EnumTypeWrapper):
    __slots__ = ()
    TIME_INTERVAL_UNIT_UNSPECIFIED: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_MILLISECONDS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_SECONDS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_MINUTES: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_HOURS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_DAYS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_WEEKS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_MONTHS: _ClassVar[TimeIntervalUnit]
    TIME_INTERVAL_UNIT_YEARS: _ClassVar[TimeIntervalUnit]
RELATIONSHIP_CARDINALITY_UNSPECIFIED: RelationshipCardinality
RELATIONSHIP_CARDINALITY_ONE_TO_ONE: RelationshipCardinality
RELATIONSHIP_CARDINALITY_ONE_TO_MANY: RelationshipCardinality
RELATIONSHIP_CARDINALITY_MANY_TO_MANY: RelationshipCardinality
RELATIONSHIP_ROLE_UNSPECIFIED: RelationshipRole
RELATIONSHIP_ROLE_ORIGIN: RelationshipRole
RELATIONSHIP_ROLE_DESTINATION: RelationshipRole
TIME_INTERVAL_UNIT_UNSPECIFIED: TimeIntervalUnit
TIME_INTERVAL_UNIT_MILLISECONDS: TimeIntervalUnit
TIME_INTERVAL_UNIT_SECONDS: TimeIntervalUnit
TIME_INTERVAL_UNIT_MINUTES: TimeIntervalUnit
TIME_INTERVAL_UNIT_HOURS: TimeIntervalUnit
TIME_INTERVAL_UNIT_DAYS: TimeIntervalUnit
TIME_INTERVAL_UNIT_WEEKS: TimeIntervalUnit
TIME_INTERVAL_UNIT_MONTHS: TimeIntervalUnit
TIME_INTERVAL_UNIT_YEARS: TimeIntervalUnit

class ServiceDescriptor(_message.Message):
    __slots__ = ("service_id", "name", "description", "spatial_reference", "extent", "capabilities", "max_record_count")
    SERVICE_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    SPATIAL_REFERENCE_FIELD_NUMBER: _ClassVar[int]
    EXTENT_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    MAX_RECORD_COUNT_FIELD_NUMBER: _ClassVar[int]
    service_id: str
    name: str
    description: str
    spatial_reference: _common_pb2.SpatialReference
    extent: _common_pb2.Extent
    capabilities: FeatureCapabilities
    max_record_count: int
    def __init__(self, service_id: _Optional[str] = ..., name: _Optional[str] = ..., description: _Optional[str] = ..., spatial_reference: _Optional[_Union[_common_pb2.SpatialReference, _Mapping]] = ..., extent: _Optional[_Union[_common_pb2.Extent, _Mapping]] = ..., capabilities: _Optional[_Union[FeatureCapabilities, _Mapping]] = ..., max_record_count: _Optional[int] = ...) -> None: ...

class LayerSummary(_message.Message):
    __slots__ = ("layer_id", "name", "description", "geometry_type")
    LAYER_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    GEOMETRY_TYPE_FIELD_NUMBER: _ClassVar[int]
    layer_id: int
    name: str
    description: str
    geometry_type: _common_pb2.GeometryType
    def __init__(self, layer_id: _Optional[int] = ..., name: _Optional[str] = ..., description: _Optional[str] = ..., geometry_type: _Optional[_Union[_common_pb2.GeometryType, str]] = ...) -> None: ...

class LayerDescriptor(_message.Message):
    __slots__ = ("service_id", "layer_id", "name", "description", "geometry_type", "spatial_reference", "extent", "object_id_field", "global_id_field", "display_field", "fields", "subtypes", "templates", "relationships", "capabilities", "max_record_count", "has_z", "has_m", "time_info", "editing_info", "attachment_limits")
    SERVICE_ID_FIELD_NUMBER: _ClassVar[int]
    LAYER_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    GEOMETRY_TYPE_FIELD_NUMBER: _ClassVar[int]
    SPATIAL_REFERENCE_FIELD_NUMBER: _ClassVar[int]
    EXTENT_FIELD_NUMBER: _ClassVar[int]
    OBJECT_ID_FIELD_FIELD_NUMBER: _ClassVar[int]
    GLOBAL_ID_FIELD_FIELD_NUMBER: _ClassVar[int]
    DISPLAY_FIELD_FIELD_NUMBER: _ClassVar[int]
    FIELDS_FIELD_NUMBER: _ClassVar[int]
    SUBTYPES_FIELD_NUMBER: _ClassVar[int]
    TEMPLATES_FIELD_NUMBER: _ClassVar[int]
    RELATIONSHIPS_FIELD_NUMBER: _ClassVar[int]
    CAPABILITIES_FIELD_NUMBER: _ClassVar[int]
    MAX_RECORD_COUNT_FIELD_NUMBER: _ClassVar[int]
    HAS_Z_FIELD_NUMBER: _ClassVar[int]
    HAS_M_FIELD_NUMBER: _ClassVar[int]
    TIME_INFO_FIELD_NUMBER: _ClassVar[int]
    EDITING_INFO_FIELD_NUMBER: _ClassVar[int]
    ATTACHMENT_LIMITS_FIELD_NUMBER: _ClassVar[int]
    service_id: str
    layer_id: int
    name: str
    description: str
    geometry_type: _common_pb2.GeometryType
    spatial_reference: _common_pb2.SpatialReference
    extent: _common_pb2.Extent
    object_id_field: str
    global_id_field: str
    display_field: str
    fields: _containers.RepeatedCompositeFieldContainer[LayerFieldDescriptor]
    subtypes: SubtypeDefinition
    templates: _containers.RepeatedCompositeFieldContainer[FeatureTemplate]
    relationships: _containers.RepeatedCompositeFieldContainer[RelationshipDescriptor]
    capabilities: FeatureCapabilities
    max_record_count: int
    has_z: bool
    has_m: bool
    time_info: LayerTimeInfo
    editing_info: LayerEditingInfo
    attachment_limits: AttachmentLimits
    def __init__(self, service_id: _Optional[str] = ..., layer_id: _Optional[int] = ..., name: _Optional[str] = ..., description: _Optional[str] = ..., geometry_type: _Optional[_Union[_common_pb2.GeometryType, str]] = ..., spatial_reference: _Optional[_Union[_common_pb2.SpatialReference, _Mapping]] = ..., extent: _Optional[_Union[_common_pb2.Extent, _Mapping]] = ..., object_id_field: _Optional[str] = ..., global_id_field: _Optional[str] = ..., display_field: _Optional[str] = ..., fields: _Optional[_Iterable[_Union[LayerFieldDescriptor, _Mapping]]] = ..., subtypes: _Optional[_Union[SubtypeDefinition, _Mapping]] = ..., templates: _Optional[_Iterable[_Union[FeatureTemplate, _Mapping]]] = ..., relationships: _Optional[_Iterable[_Union[RelationshipDescriptor, _Mapping]]] = ..., capabilities: _Optional[_Union[FeatureCapabilities, _Mapping]] = ..., max_record_count: _Optional[int] = ..., has_z: bool = ..., has_m: bool = ..., time_info: _Optional[_Union[LayerTimeInfo, _Mapping]] = ..., editing_info: _Optional[_Union[LayerEditingInfo, _Mapping]] = ..., attachment_limits: _Optional[_Union[AttachmentLimits, _Mapping]] = ...) -> None: ...

class LayerFieldDescriptor(_message.Message):
    __slots__ = ("definition", "editable", "default_value", "domain", "precision", "scale")
    DEFINITION_FIELD_NUMBER: _ClassVar[int]
    EDITABLE_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_VALUE_FIELD_NUMBER: _ClassVar[int]
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    PRECISION_FIELD_NUMBER: _ClassVar[int]
    SCALE_FIELD_NUMBER: _ClassVar[int]
    definition: _common_pb2.FieldDefinition
    editable: bool
    default_value: _common_pb2.AttributeValue
    domain: FieldDomain
    precision: int
    scale: int
    def __init__(self, definition: _Optional[_Union[_common_pb2.FieldDefinition, _Mapping]] = ..., editable: bool = ..., default_value: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., domain: _Optional[_Union[FieldDomain, _Mapping]] = ..., precision: _Optional[int] = ..., scale: _Optional[int] = ...) -> None: ...

class FieldDomain(_message.Message):
    __slots__ = ("name", "coded_values", "range", "merge_policy", "split_policy")
    NAME_FIELD_NUMBER: _ClassVar[int]
    CODED_VALUES_FIELD_NUMBER: _ClassVar[int]
    RANGE_FIELD_NUMBER: _ClassVar[int]
    MERGE_POLICY_FIELD_NUMBER: _ClassVar[int]
    SPLIT_POLICY_FIELD_NUMBER: _ClassVar[int]
    name: str
    coded_values: CodedValueDomain
    range: RangeDomain
    merge_policy: str
    split_policy: str
    def __init__(self, name: _Optional[str] = ..., coded_values: _Optional[_Union[CodedValueDomain, _Mapping]] = ..., range: _Optional[_Union[RangeDomain, _Mapping]] = ..., merge_policy: _Optional[str] = ..., split_policy: _Optional[str] = ...) -> None: ...

class CodedValueDomain(_message.Message):
    __slots__ = ("values",)
    VALUES_FIELD_NUMBER: _ClassVar[int]
    values: _containers.RepeatedCompositeFieldContainer[DomainCodedValue]
    def __init__(self, values: _Optional[_Iterable[_Union[DomainCodedValue, _Mapping]]] = ...) -> None: ...

class DomainCodedValue(_message.Message):
    __slots__ = ("code", "name", "description")
    CODE_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    code: _common_pb2.AttributeValue
    name: str
    description: str
    def __init__(self, code: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., name: _Optional[str] = ..., description: _Optional[str] = ...) -> None: ...

class RangeDomain(_message.Message):
    __slots__ = ("minimum", "maximum")
    MINIMUM_FIELD_NUMBER: _ClassVar[int]
    MAXIMUM_FIELD_NUMBER: _ClassVar[int]
    minimum: _common_pb2.AttributeValue
    maximum: _common_pb2.AttributeValue
    def __init__(self, minimum: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., maximum: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ...) -> None: ...

class SubtypeDefinition(_message.Message):
    __slots__ = ("field", "default_code", "subtypes")
    FIELD_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_CODE_FIELD_NUMBER: _ClassVar[int]
    SUBTYPES_FIELD_NUMBER: _ClassVar[int]
    field: str
    default_code: _common_pb2.AttributeValue
    subtypes: _containers.RepeatedCompositeFieldContainer[LayerSubtype]
    def __init__(self, field: _Optional[str] = ..., default_code: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., subtypes: _Optional[_Iterable[_Union[LayerSubtype, _Mapping]]] = ...) -> None: ...

class LayerSubtype(_message.Message):
    __slots__ = ("code", "name", "field_overrides", "templates")
    class FieldOverridesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: SubtypeFieldOverride
        def __init__(self, key: _Optional[str] = ..., value: _Optional[_Union[SubtypeFieldOverride, _Mapping]] = ...) -> None: ...
    CODE_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    FIELD_OVERRIDES_FIELD_NUMBER: _ClassVar[int]
    TEMPLATES_FIELD_NUMBER: _ClassVar[int]
    code: _common_pb2.AttributeValue
    name: str
    field_overrides: _containers.MessageMap[str, SubtypeFieldOverride]
    templates: _containers.RepeatedCompositeFieldContainer[FeatureTemplate]
    def __init__(self, code: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., name: _Optional[str] = ..., field_overrides: _Optional[_Mapping[str, SubtypeFieldOverride]] = ..., templates: _Optional[_Iterable[_Union[FeatureTemplate, _Mapping]]] = ...) -> None: ...

class SubtypeFieldOverride(_message.Message):
    __slots__ = ("default_value", "domain", "clear_domain")
    DEFAULT_VALUE_FIELD_NUMBER: _ClassVar[int]
    DOMAIN_FIELD_NUMBER: _ClassVar[int]
    CLEAR_DOMAIN_FIELD_NUMBER: _ClassVar[int]
    default_value: _common_pb2.AttributeValue
    domain: FieldDomain
    clear_domain: bool
    def __init__(self, default_value: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ..., domain: _Optional[_Union[FieldDomain, _Mapping]] = ..., clear_domain: bool = ...) -> None: ...

class FeatureTemplate(_message.Message):
    __slots__ = ("name", "description", "default_attributes")
    class DefaultAttributesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: _common_pb2.AttributeValue
        def __init__(self, key: _Optional[str] = ..., value: _Optional[_Union[_common_pb2.AttributeValue, _Mapping]] = ...) -> None: ...
    NAME_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_ATTRIBUTES_FIELD_NUMBER: _ClassVar[int]
    name: str
    description: str
    default_attributes: _containers.MessageMap[str, _common_pb2.AttributeValue]
    def __init__(self, name: _Optional[str] = ..., description: _Optional[str] = ..., default_attributes: _Optional[_Mapping[str, _common_pb2.AttributeValue]] = ...) -> None: ...

class RelationshipDescriptor(_message.Message):
    __slots__ = ("relationship_id", "name", "related_layer_id", "origin_key_field", "destination_key_field", "cardinality", "role", "composite", "description")
    RELATIONSHIP_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    RELATED_LAYER_ID_FIELD_NUMBER: _ClassVar[int]
    ORIGIN_KEY_FIELD_FIELD_NUMBER: _ClassVar[int]
    DESTINATION_KEY_FIELD_FIELD_NUMBER: _ClassVar[int]
    CARDINALITY_FIELD_NUMBER: _ClassVar[int]
    ROLE_FIELD_NUMBER: _ClassVar[int]
    COMPOSITE_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    relationship_id: int
    name: str
    related_layer_id: int
    origin_key_field: str
    destination_key_field: str
    cardinality: RelationshipCardinality
    role: RelationshipRole
    composite: bool
    description: str
    def __init__(self, relationship_id: _Optional[int] = ..., name: _Optional[str] = ..., related_layer_id: _Optional[int] = ..., origin_key_field: _Optional[str] = ..., destination_key_field: _Optional[str] = ..., cardinality: _Optional[_Union[RelationshipCardinality, str]] = ..., role: _Optional[_Union[RelationshipRole, str]] = ..., composite: bool = ..., description: _Optional[str] = ...) -> None: ...

class FeatureCapabilities(_message.Message):
    __slots__ = ("query", "query_stream", "create", "update", "delete", "query_related", "apply_service_edits", "use_global_ids", "list_attachments", "upload_attachments", "delete_attachments", "query_time", "query_statistics", "query_distinct", "query_order_by", "query_pagination")
    QUERY_FIELD_NUMBER: _ClassVar[int]
    QUERY_STREAM_FIELD_NUMBER: _ClassVar[int]
    CREATE_FIELD_NUMBER: _ClassVar[int]
    UPDATE_FIELD_NUMBER: _ClassVar[int]
    DELETE_FIELD_NUMBER: _ClassVar[int]
    QUERY_RELATED_FIELD_NUMBER: _ClassVar[int]
    APPLY_SERVICE_EDITS_FIELD_NUMBER: _ClassVar[int]
    USE_GLOBAL_IDS_FIELD_NUMBER: _ClassVar[int]
    LIST_ATTACHMENTS_FIELD_NUMBER: _ClassVar[int]
    UPLOAD_ATTACHMENTS_FIELD_NUMBER: _ClassVar[int]
    DELETE_ATTACHMENTS_FIELD_NUMBER: _ClassVar[int]
    QUERY_TIME_FIELD_NUMBER: _ClassVar[int]
    QUERY_STATISTICS_FIELD_NUMBER: _ClassVar[int]
    QUERY_DISTINCT_FIELD_NUMBER: _ClassVar[int]
    QUERY_ORDER_BY_FIELD_NUMBER: _ClassVar[int]
    QUERY_PAGINATION_FIELD_NUMBER: _ClassVar[int]
    query: bool
    query_stream: bool
    create: bool
    update: bool
    delete: bool
    query_related: bool
    apply_service_edits: bool
    use_global_ids: bool
    list_attachments: bool
    upload_attachments: bool
    delete_attachments: bool
    query_time: bool
    query_statistics: bool
    query_distinct: bool
    query_order_by: bool
    query_pagination: bool
    def __init__(self, query: bool = ..., query_stream: bool = ..., create: bool = ..., update: bool = ..., delete: bool = ..., query_related: bool = ..., apply_service_edits: bool = ..., use_global_ids: bool = ..., list_attachments: bool = ..., upload_attachments: bool = ..., delete_attachments: bool = ..., query_time: bool = ..., query_statistics: bool = ..., query_distinct: bool = ..., query_order_by: bool = ..., query_pagination: bool = ...) -> None: ...

class LayerTimeInfo(_message.Message):
    __slots__ = ("start_field", "end_field", "time_zone", "respects_daylight_saving", "extent_start_utc_ms", "extent_end_utc_ms", "default_interval", "interval_unit")
    START_FIELD_FIELD_NUMBER: _ClassVar[int]
    END_FIELD_FIELD_NUMBER: _ClassVar[int]
    TIME_ZONE_FIELD_NUMBER: _ClassVar[int]
    RESPECTS_DAYLIGHT_SAVING_FIELD_NUMBER: _ClassVar[int]
    EXTENT_START_UTC_MS_FIELD_NUMBER: _ClassVar[int]
    EXTENT_END_UTC_MS_FIELD_NUMBER: _ClassVar[int]
    DEFAULT_INTERVAL_FIELD_NUMBER: _ClassVar[int]
    INTERVAL_UNIT_FIELD_NUMBER: _ClassVar[int]
    start_field: str
    end_field: str
    time_zone: str
    respects_daylight_saving: bool
    extent_start_utc_ms: int
    extent_end_utc_ms: int
    default_interval: float
    interval_unit: TimeIntervalUnit
    def __init__(self, start_field: _Optional[str] = ..., end_field: _Optional[str] = ..., time_zone: _Optional[str] = ..., respects_daylight_saving: bool = ..., extent_start_utc_ms: _Optional[int] = ..., extent_end_utc_ms: _Optional[int] = ..., default_interval: _Optional[float] = ..., interval_unit: _Optional[_Union[TimeIntervalUnit, str]] = ...) -> None: ...

class LayerEditingInfo(_message.Message):
    __slots__ = ("creator_field", "created_at_field", "editor_field", "edited_at_field", "editor_tracking_enabled", "ownership_access_control_enabled", "allow_update_others", "allow_delete_others", "last_edit_utc_ms")
    CREATOR_FIELD_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_FIELD_NUMBER: _ClassVar[int]
    EDITOR_FIELD_FIELD_NUMBER: _ClassVar[int]
    EDITED_AT_FIELD_FIELD_NUMBER: _ClassVar[int]
    EDITOR_TRACKING_ENABLED_FIELD_NUMBER: _ClassVar[int]
    OWNERSHIP_ACCESS_CONTROL_ENABLED_FIELD_NUMBER: _ClassVar[int]
    ALLOW_UPDATE_OTHERS_FIELD_NUMBER: _ClassVar[int]
    ALLOW_DELETE_OTHERS_FIELD_NUMBER: _ClassVar[int]
    LAST_EDIT_UTC_MS_FIELD_NUMBER: _ClassVar[int]
    creator_field: str
    created_at_field: str
    editor_field: str
    edited_at_field: str
    editor_tracking_enabled: bool
    ownership_access_control_enabled: bool
    allow_update_others: bool
    allow_delete_others: bool
    last_edit_utc_ms: int
    def __init__(self, creator_field: _Optional[str] = ..., created_at_field: _Optional[str] = ..., editor_field: _Optional[str] = ..., edited_at_field: _Optional[str] = ..., editor_tracking_enabled: bool = ..., ownership_access_control_enabled: bool = ..., allow_update_others: bool = ..., allow_delete_others: bool = ..., last_edit_utc_ms: _Optional[int] = ...) -> None: ...

class AttachmentLimits(_message.Message):
    __slots__ = ("max_file_bytes", "max_attachments_per_feature", "max_total_bytes_per_feature", "allowed_content_types", "max_unary_upload_bytes", "max_chunk_bytes")
    MAX_FILE_BYTES_FIELD_NUMBER: _ClassVar[int]
    MAX_ATTACHMENTS_PER_FEATURE_FIELD_NUMBER: _ClassVar[int]
    MAX_TOTAL_BYTES_PER_FEATURE_FIELD_NUMBER: _ClassVar[int]
    ALLOWED_CONTENT_TYPES_FIELD_NUMBER: _ClassVar[int]
    MAX_UNARY_UPLOAD_BYTES_FIELD_NUMBER: _ClassVar[int]
    MAX_CHUNK_BYTES_FIELD_NUMBER: _ClassVar[int]
    max_file_bytes: int
    max_attachments_per_feature: int
    max_total_bytes_per_feature: int
    allowed_content_types: _containers.RepeatedScalarFieldContainer[str]
    max_unary_upload_bytes: int
    max_chunk_bytes: int
    def __init__(self, max_file_bytes: _Optional[int] = ..., max_attachments_per_feature: _Optional[int] = ..., max_total_bytes_per_feature: _Optional[int] = ..., allowed_content_types: _Optional[_Iterable[str]] = ..., max_unary_upload_bytes: _Optional[int] = ..., max_chunk_bytes: _Optional[int] = ...) -> None: ...
