"""Functions a read-only query may call, by dialect.

A deny-list of names cannot keep up with every engine: PostgreSQL's ``query_to_xml('select ...')``
runs the SQL inside its argument, past the table allow-list and the PII masking. So a function that
sqlglot does not know is refused unless it is listed here as a plain read of its arguments, or the
operator opened it with ``AUTO_ONTOLOGY_ALLOWED_FUNCTIONS``. Functions sqlglot does know, and both
kinds of opened ones, still go through the deny-list in :mod:`auto_ontology_mcp.sqlcheck`.

To list a function here it has to compute its result from its arguments alone: no SQL text, no file,
network, server setting, lock, sequence or session state.
"""

from __future__ import annotations

from functools import lru_cache

from sqlglot.dialects.dialect import Dialect


def _names(text: str) -> frozenset[str]:
    return frozenset(text.split())


_COMMON = _names("""
    abs acos acosh asin asinh atan atan2 atanh cbrt ceil ceiling char_length character_length chr coalesce concat
    concat_ws cos cosh cot degrees div exp floor greatest ifnull initcap instr isnull least left length ln log log10
    log2 lower lpad ltrim mod now nullif nvl octet_length pi position pow power radians repeat replace reverse right
    round rpad rtrim sign sin sinh soundex space sqrt strpos substr substring tan tanh translate trim trunc truncate
    upper avg count max min sum stddev stddev_pop stddev_samp variance var_pop var_samp corr covar_pop covar_samp
    median mode row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value
    regexp_replace regexp_substr regexp_instr regexp_count regexp_like levenshtein md5 sha1 sha256
""")

# Geometry libraries (PostGIS, MySQL, DuckDB, Snowflake, BigQuery) name every function st_*.
_SAFE_PREFIXES = ("st_",)

_POSTGRES = _names("""
    age ascii btrim bit_length convert_from convert_to decode encode factorial format gcd lcm overlay parse_ident
    quote_ident quote_literal quote_nullable regexp_match regexp_matches regexp_split_to_array regexp_split_to_table
    split_part starts_with string_to_array string_to_table to_hex to_ascii unistr normalize casefold
    to_char to_date to_number to_timestamp date_part date_trunc date_bin date_add date_subtract make_date make_time
    make_timestamp make_timestamptz make_interval justify_days justify_hours justify_interval isfinite extract
    clock_timestamp statement_timestamp transaction_timestamp timeofday timezone
    width_bucket scale min_scale trim_scale erf erfc gamma lgamma random random_normal log1p
    array_agg array_append array_cat array_dims array_fill array_length array_lower array_ndims array_position
    array_positions array_prepend array_remove array_replace array_reverse array_sample array_shuffle array_sort
    array_to_string array_upper cardinality trim_array unnest generate_series generate_subscripts
    string_agg bool_and bool_or every bit_and bit_or bit_xor any_value regr_avgx regr_avgy regr_count regr_intercept
    regr_r2 regr_slope regr_sxx regr_sxy regr_syy percentile_cont percentile_disc grouping
    to_json to_jsonb array_to_json row_to_json json_build_array jsonb_build_array json_build_object
    jsonb_build_object json_object jsonb_object json_agg jsonb_agg json_agg_strict jsonb_agg_strict json_object_agg
    jsonb_object_agg json_object_agg_strict jsonb_object_agg_strict json_array_elements jsonb_array_elements
    json_array_elements_text jsonb_array_elements_text json_array_length jsonb_array_length json_each jsonb_each
    json_each_text jsonb_each_text json_extract_path jsonb_extract_path json_extract_path_text jsonb_extract_path_text
    json_object_keys jsonb_object_keys json_populate_record jsonb_populate_record json_populate_recordset
    jsonb_populate_recordset json_to_record jsonb_to_record json_to_recordset jsonb_to_recordset json_strip_nulls
    jsonb_strip_nulls jsonb_set jsonb_set_lax jsonb_insert jsonb_pretty json_typeof jsonb_typeof jsonb_path_exists
    jsonb_path_match jsonb_path_query jsonb_path_query_array jsonb_path_query_first jsonb_path_exists_tz
    jsonb_path_match_tz jsonb_path_query_tz jsonb_path_query_array_tz jsonb_path_query_first_tz json_value json_query
    json_exists json_scalar json_serialize
    to_tsvector to_tsquery plainto_tsquery phraseto_tsquery websearch_to_tsquery ts_rank ts_rank_cd ts_headline
    ts_debug ts_lexize ts_parse ts_token_type ts_delete ts_filter array_to_tsvector
    json_to_tsvector jsonb_to_tsvector tsvector_to_array setweight strip numnode querytree tsquery_phrase
    get_current_ts_config
    similarity word_similarity strict_word_similarity show_trgm unaccent levenshtein_less_equal metaphone dmetaphone
    dmetaphone_alt difference daitch_mokotoff
    cosine_distance l2_distance l1_distance inner_product negative_inner_product vector_dims vector_norm
    l2_normalize binary_quantize subvector hamming_distance jaccard_distance
    hstore akeys avals skeys svals hstore_to_json hstore_to_jsonb
    lower_inc upper_inc lower_inf upper_inf isempty range_merge range_agg range_intersect_agg multirange numrange
    int4range int8range tsrange tstzrange daterange
    host hostmask netmask network broadcast masklen abbrev family text inet_merge inet_same_family
    sha224 sha384 sha512 digest get_bit get_byte bit_count crc32 crc32c
    gen_random_uuid uuidv4 uuidv7 uuid_extract_timestamp uuid_extract_version uuid_generate_v4
    xmlagg xmlcomment xmlconcat xmlelement xmlforest xpath xpath_exists xml_is_well_formed
    pg_typeof pg_size_pretty pg_size_bytes pg_column_size num_nonnulls num_nulls row
    area center diameter height width path point polygon radius circle box lseg line npoints isopen isclosed
    time_bucket time_bucket_gapfill locf interpolate first last histogram
""")

_REDSHIFT = _names("""
    dateadd datediff date_cmp date_part_year getdate sysdate last_day months_between next_day add_months convert_timezone
    to_timestamp listagg ratio_to_report approximate nvl2 decode strtol len charindex bpcharcmp btrim crc32 fnv_hash
    func_sha1 json_extract_path_text json_extract_array_element_text json_array_length json_parse json_serialize
    json_typeof is_valid_json is_valid_json_array get_array_length array_concat array_flatten subarray split_to_array
    object_transform can_json_parse regexp_substr dexp dlog1 dlog10 trunc interval_cmp timezone
""")

_MYSQL = _names("""
    adddate addtime ascii bin bin_to_uuid bit_and bit_count bit_length bit_or bit_xor char coercibility collation compress
    conv convert convert_tz crc32 curdate curtime date date_add date_format date_sub datediff day dayname dayofmonth
    dayofweek dayofyear elt export_set extract field find_in_set format from_base64 from_days from_unixtime get_format
    grouping hex hour if inet6_aton inet6_ntoa inet_aton inet_ntoa insert interval is_ipv4 is_ipv6 is_uuid
    json_array json_array_append json_array_insert json_arrayagg json_contains json_contains_path json_depth
    json_extract json_insert json_keys json_length json_merge_patch json_merge_preserve json_object json_objectagg
    json_overlaps json_pretty json_quote json_remove json_replace json_schema_valid json_search json_set json_storage_size
    json_type json_unquote json_valid json_value
    last_day lcase locate make_set makedate maketime match microsecond mid minute month monthname name_const oct ord
    period_add period_diff quarter quote rand sec_to_time second sha sha2 std str_to_date strcmp subdate
    substring_index subtime sysdate time time_format time_to_sec timediff timestamp timestampadd timestampdiff to_base64
    to_days to_seconds ucase uncompress uncompressed_length unhex unix_timestamp utc_date utc_time utc_timestamp
    uuid uuid_to_bin week weekday weekofyear weight_string year yearweek any_value group_concat
    distance vector_dim string_to_vector vector_to_string
""")

_SQLITE = _names("""
    acos char date datetime format group_concat hex highlight bm25 snippet offsets matchinfo iif
    json json_array json_array_length json_each json_error_position json_extract json_group_array json_group_object
    json_insert json_object json_patch json_pretty json_quote json_remove json_replace json_set json_tree json_type
    json_valid jsonb jsonb_array jsonb_extract jsonb_group_array jsonb_group_object jsonb_insert jsonb_object
    jsonb_patch jsonb_remove jsonb_replace jsonb_set julianday likelihood likely unlikely printf quote random
    strftime string_agg time timediff total typeof unicode unixepoch unhex unistr generate_series octet_length
    fts5_source_id sqlite_source_id subtype
    vec_distance_cosine vec_distance_l1 vec_distance_l2 vec_f32 vec_int8 vec_length vec_normalize vec_to_json
    percentile percentile_cont percentile_disc
""")

_DUCKDB = _names("""
    age any_value approx_count_distinct approx_quantile approx_top_k arbitrary arg_max arg_max_null arg_min arg_min_null
    argmax argmin max_by min_by array_agg array_aggregate array_append array_apply array_cat array_concat
    array_contains array_cosine_distance array_cosine_similarity array_cross_product array_distance array_distinct
    array_extract array_filter array_grade_up array_has array_has_all array_has_any array_indexof array_inner_product
    array_intersect array_length array_negative_dot_product array_negative_inner_product array_pop_back
    array_pop_front array_position array_prepend array_push_back array_push_front array_reduce array_resize
    array_reverse array_reverse_sort array_select array_slice array_sort array_to_json array_to_string array_transform
    array_unique array_value array_where array_zip ascii bar base64 bin bit_and bit_count bit_length bit_or bit_xor
    bitstring bitstring_agg bool_and bool_or cardinality century chr contains countif count_if count_star
    current_localtime current_localtimestamp date_add date_diff date_part date_sub date_trunc datediff datepart datesub
    datetrunc day dayname dayofmonth dayofweek dayofyear decade decode editdist3 element_at encode ends_with entropy
    enum_first enum_last enum_range enum_range_boundary epoch epoch_ms epoch_ns epoch_us era even
    factorial favg fdiv first flatten fmod format format_bytes formatreadabledecimalsize formatreadablesize from_base64
    from_binary from_hex from_json from_json_strict fsum gamma gcd gen_random_uuid generate_series generate_subscripts
    grade_up greatest_common_divisor grouping hamming hash hex histogram histogram_exact histogram_values hour
    isfinite isinf isnan isodow isoyear jaccard jaro_similarity jaro_winkler_similarity
    json json_array json_array_length json_contains json_each json_exists json_extract
    json_extract_path json_extract_path_text json_extract_string json_group_array json_group_object
    json_group_structure json_keys json_merge_patch json_object json_pretty json_quote json_structure json_transform
    json_transform_strict json_tree json_type json_valid json_value julian kahan_sum kurtosis kurtosis_pop last
    last_day lcase lcm least_common_multiple len lgamma list list_aggr list_aggregate list_any_value list_append
    list_apply list_approx_count_distinct list_avg list_bit_and list_bit_or list_bit_xor list_bool_and list_bool_or
    list_cat list_concat list_contains list_cosine_distance list_cosine_similarity list_count list_distance list_distinct
    list_element list_entropy list_extract list_filter list_first list_grade_up list_has list_has_all list_has_any
    list_histogram list_indexof list_inner_product list_intersect list_kurtosis list_last list_mad list_max list_median
    list_min list_mode list_pack list_position list_prepend list_product list_reduce list_resize list_reverse
    list_reverse_sort list_select list_sem list_skewness list_slice list_sort list_stddev_pop list_stddev_samp
    list_string_agg list_sum list_transform list_unique list_value list_var_pop list_var_samp list_where list_zip
    listagg mad make_date make_time make_timestamp make_timestamp_ms make_timestamp_ns make_timestamptz map map_concat
    map_contains map_entries map_extract map_extract_value map_from_entries map_keys map_values microsecond millennium
    millisecond minute mismatches month monthname multiply nanosecond nfc_normalize normalized_interval
    ord parse_dirname parse_dirpath parse_filename parse_path prefix printf product quantile
    quantile_cont quantile_disc quarter random range regexp_escape regexp_extract regexp_extract_all regexp_full_match
    regexp_matches regexp_split_to_array regexp_split_to_table regr_avgx regr_avgy regr_count regr_intercept regr_r2
    regr_slope regr_sxx regr_sxy regr_syy reservoir_quantile round_even roundbankers row row_to_json second sem
    signbit skewness split split_part starts_with str_split str_split_regex strftime string_agg string_split
    string_split_regex string_to_array strip_accents strlen strptime struct_concat struct_extract struct_insert
    struct_pack struct_update subtract substring_grapheme sumkahan suffix time_bucket timezone timezone_hour
    timezone_minute to_base to_base64 to_binary to_centuries to_char to_days to_decades to_hex to_hours to_json
    to_microseconds to_millennia to_milliseconds to_minutes to_months to_quarters to_seconds to_timestamp to_weeks
    to_years today transaction_timestamp try_strptime typeof ucase unbin unhex unicode union_extract
    union_tag union_value unnest url_decode url_encode uuid uuidv4 uuidv7 vector_type wavg week weekday
    weekofyear weighted_avg xor year yearweek match_bm25 stem
""")

_TSQL = _names("""
    ascii char charindex choose checksum checksum_agg binary_checksum compress concat convert cast count_big datalength
    dateadd datediff datediff_big datefromparts datename datepart datetime2fromparts datetimefromparts
    datetimeoffsetfromparts datetrunc day decompress difference eomonth format getdate getutcdate greatest grouping
    grouping_id hashbytes iif isdate isjson isnumeric json_array json_arrayagg json_contains json_modify json_object
    json_objectagg json_path_exists json_query json_value len month nchar newid parse parsename patindex quotename
    rand replicate smalldatetimefromparts square stdev stdevp str string_agg string_escape string_split stuff
    switchoffset sysdatetime sysdatetimeoffset sysutcdatetime timefromparts todatetimeoffset try_cast try_convert
    try_parse unicode var varp year approx_count_distinct approx_percentile_cont approx_percentile_disc bit_count
    date_bucket generate_series left_shift right_shift get_bit set_bit nodes value exist openjson
    vector_distance vector_norm vector_normalize edit_distance edit_distance_similarity jaro_winkler_distance
    jaro_winkler_similarity
""")

_ORACLE = _names("""
    add_months ascii asciistr bin_to_num bitand cardinality chartorowid collect compose convert current_date
    current_timestamp dbtimezone decode decompose dump empty_blob empty_clob extract extractvalue from_tz group_id
    grouping grouping_id hextoraw json_array json_arrayagg json_dataguide json_exists json_mergepatch json_object
    json_objectagg json_query json_scalar json_serialize json_transform json_value last_day lengthb lengthc listagg
    lnnvl localtimestamp months_between nanvl nchr new_time next_day nls_initcap nls_lower nls_upper nlssort
    numtodsinterval numtoyminterval nvl2 ora_hash percentile_cont percentile_disc rawtohex rawtonhex ratio_to_report
    regr_avgx regr_avgy regr_count regr_intercept regr_r2 regr_slope regr_sxx regr_sxy regr_syy remainder rowidtochar
    score sessiontimezone standard_hash stats_mode substrb substrc substr2 substr4 sysdate sys_extract_utc
    systimestamp to_binary_double to_binary_float to_blob to_char to_clob to_date to_dsinterval to_multi_byte to_nchar
    to_number to_single_byte to_timestamp to_timestamp_tz to_yminterval treat tz_offset unistr validate_conversion
    vsize wm_concat width_bucket xmlagg xmlcast xmlcdata xmlcolattval xmlcomment xmlconcat xmlelement xmlexists xmlforest
    xmlparse xmlquery xmlserialize approx_count_distinct any_value contains vector_distance
""")

_SNOWFLAKE = _names("""
    add_months any_value approx_count_distinct approx_percentile approx_top_k array_agg array_append array_cat
    array_compact array_construct array_construct_compact array_contains array_distinct array_except array_flatten
    array_generate_range array_insert array_intersection array_max array_min array_position array_prepend array_remove
    array_size array_slice array_sort array_to_string array_union_agg array_unique_agg arrays_overlap arrays_to_object
    as_array as_boolean as_char as_date as_decimal as_double as_integer as_number as_object as_varchar ascii base64_decode_string
    base64_encode bitand bitor bitxor bitand_agg bitor_agg booland booland_agg boolor boolor_agg charindex check_json
    collate compress contains convert_timezone count_if date_from_parts date_part date_trunc dateadd datediff dayname
    div0 div0null editdistance endswith equal_null factorial flatten get get_ignore_case get_path grouping grouping_id
    h3_latlng_to_cell hash hash_agg haversine hex_decode_string hex_encode hll iff ilike insert is_array is_boolean is_date
    is_integer is_null_value is_object is_varchar jarowinkler_similarity json_extract_path_text kurtosis last_day
    like_all like_any listagg max_by min_by minhash monthname months_between next_day normal nullifzero nvl2
    object_agg object_construct object_construct_keep_null object_delete object_insert object_keys object_pick
    parse_json parse_url parse_xml percentile_cont percentile_disc previous_day ratio_to_report regexp_substr_all
    regr_slope regr_intercept regr_r2 rlike rtrimmed_length sha2 skew split split_part split_to_table square startswith
    strip_null_value strtok strtok_to_array sysdate time_from_parts time_slice timeadd timediff timestamp_from_parts
    timestamp_ntz_from_parts timestampadd timestampdiff to_array to_boolean to_char to_date to_decimal to_double to_json
    to_number to_object to_time to_timestamp to_timestamp_ltz to_timestamp_ntz to_timestamp_tz to_varchar to_variant
    to_xml try_base64_decode_string try_parse_json try_to_boolean try_to_date try_to_decimal try_to_double
    try_to_number try_to_time try_to_timestamp try_to_timestamp_ntz typeof uniform unicode uuid_string vector_cosine_similarity
    vector_inner_product vector_l2_distance width_bucket xmlget zeroifnull zipf search search_ip
""")

_BIGQUERY = _names("""
    any_value approx_count_distinct approx_quantiles approx_top_count approx_top_sum array_agg array_concat
    array_concat_agg array_length array_reverse array_to_string ascii bit_and bit_count bit_or bit_xor bool bool_array
    byte_length code_points_to_bytes code_points_to_string collate contains_substr cosine_distance countif current_date
    current_datetime current_time current_timestamp date date_add date_bucket date_diff date_from_unix_date date_sub
    date_trunc datetime datetime_add datetime_bucket datetime_diff datetime_sub datetime_trunc edit_distance ends_with
    euclidean_distance extract farm_fingerprint float64 format format_date format_datetime format_time format_timestamp
    from_base32 from_base64 from_hex generate_array generate_date_array generate_timestamp_array generate_uuid grouping
    ieee_divide int64 is_inf is_nan json_array json_array_append json_extract json_extract_array json_extract_scalar
    json_extract_string_array json_keys json_object json_query json_query_array json_remove json_set json_strip_nulls
    json_type json_value json_value_array justify_days justify_hours justify_interval last_day lax_bool lax_float64
    lax_int64 lax_string logical_and logical_or make_interval max_by min_by net
    normalize normalize_and_casefold offset ordinal parse_bignumeric parse_date parse_datetime parse_json parse_numeric
    parse_time parse_timestamp percentile_cont percentile_disc rand range_bucket regexp_contains regexp_extract
    regexp_extract_all reg_domain public_suffix ip_from_string ip_to_string ip_net_mask ip_trunc safe_add safe_cast
    safe_convert_bytes_to_string safe_divide safe_multiply safe_negate safe_subtract safe_offset safe_ordinal sha512
    split starts_with string string_agg time time_add time_diff time_sub time_trunc timestamp timestamp_add
    timestamp_diff timestamp_micros timestamp_millis timestamp_seconds timestamp_sub timestamp_trunc to_base32
    to_base64 to_code_points to_hex to_json to_json_string unicode unix_date unix_micros unix_millis unix_seconds search
""")

_TRINO = _names("""
    all_match any_match any_value approx_distinct approx_most_frequent approx_percentile arbitrary array_agg array_distinct
    array_except array_histogram array_intersect array_join array_max array_min array_position array_remove array_sort
    array_union arrays_overlap at_timezone bitwise_and bitwise_and_agg bitwise_not bitwise_or bitwise_or_agg bitwise_xor
    bool_and bool_or cardinality checksum chr codepoint combinations contains contains_sequence count_if date date_add
    date_diff date_format date_parse date_trunc day day_of_month day_of_week day_of_year dow doy e element_at every
    filter flatten format format_datetime format_number from_base from_base64 from_hex from_iso8601_date
    from_iso8601_timestamp from_unixtime geometric_mean hamming_distance hash_counts histogram hour human_readable_seconds
    if index infinity is_finite is_infinite is_json_scalar is_nan jaccard_index json_array json_array_contains
    json_array_get json_array_length json_exists json_extract json_extract_scalar json_format json_object json_parse
    json_query json_size json_value kurtosis last_day_of_month levenshtein_distance listagg luhn_check map map_agg
    map_concat map_entries map_filter map_from_entries map_keys map_union map_values max_by min_by minute month
    month_of_year multimap_agg nan ngrams none_match normal_cdf normalize parse_datetime parse_duration quarter rand
    random reduce reduce_agg regexp_extract regexp_extract_all regexp_position regexp_split regr_intercept regr_slope
    second sequence sha512 shuffle skewness slice split split_part split_to_map split_to_multimap starts_with
    strrpos timezone_hour timezone_minute to_base to_base64 to_char to_date to_hex to_iso8601 to_milliseconds
    to_timestamp to_unixtime to_utf8 from_utf8 transform transform_keys transform_values try try_cast typeof url_decode
    url_encode url_extract_fragment url_extract_host url_extract_parameter url_extract_path url_extract_port
    url_extract_protocol url_extract_query uuid week week_of_year width_bucket word_stem year year_of_week yow zip
    zip_with with_timezone
""")

_DATABRICKS = _names("""
    add_months aggregate any_value approx_count_distinct approx_percentile array array_agg array_append array_compact
    array_contains array_distinct array_except array_insert array_intersect array_join array_max array_min
    array_position array_prepend array_remove array_repeat array_size array_sort array_union arrays_overlap arrays_zip
    ascii base64 bin bit_and bit_count bit_or bit_xor bool_and bool_or bround btrim cardinality char charindex
    collect_list collect_set contains conv count_if crc32 curdate date date_add date_diff date_format
    date_from_unix_date date_part date_sub date_trunc dateadd datediff day dayofmonth dayofweek dayofyear decode
    element_at elt encode endswith equal_null every exists explode explode_outer factorial filter find_in_set first
    flatten forall format_number format_string from_csv from_json from_unixtime from_utc_timestamp get get_json_object
    getdate grouping grouping_id hash hex histogram_numeric hour if iff ilike inline inline_outer isnan isnotnull
    json_array_length json_object_keys json_tuple kurtosis last last_day len locate make_date make_dt_interval
    make_interval make_timestamp map map_concat map_contains_key map_entries map_filter map_from_arrays map_from_entries
    map_keys map_values max_by min_by minute month months_between named_struct nanvl negative next_day nvl2 parse_json
    parse_url percentile percentile_approx percentile_cont percentile_disc pmod posexplode posexplode_outer positive
    quarter rand randn reduce regexp_extract regexp_extract_all regr_slope regr_r2 rint rlike second sentences sequence sha
    sha2 shuffle size skewness slice sort_array split split_part stack startswith str_to_map struct substring_index
    timediff timestamp timestamp_micros timestamp_millis timestamp_seconds timestampadd timestampdiff to_char to_csv
    to_date to_json to_number to_timestamp to_unix_timestamp to_utc_timestamp transform transform_keys transform_values
    try_add try_avg try_cast try_divide try_element_at try_multiply try_subtract try_sum try_to_number try_to_timestamp
    typeof ucase unbase64 unhex unix_date unix_micros unix_millis unix_seconds unix_timestamp uuid variant_get
    weekday weekofyear width_bucket window xxhash64 year zip_with
""")

_CLICKHOUSE = _names("""
    abs any anylast argmax argmin array arrayall arrayavg arraycompact arrayconcat arraycount arraycumsum arraydifference
    arraydistinct arrayelement arrayenumerate arrayexists arrayfilter arrayfirst arrayfirstindex arrayflatten
    arrayintersect arrayjoin arraylast arraymap arraymax arraymin arrayreduce arrayreverse arrayreversesort arrayslice
    arraysort arraystringconcat arraysum arrayuniq arrayzip assumenotnull avgweighted bar base64decode base64encode bitand bitcount
    bitor bitxor cast cityhash64 concat countif countequal datediff datename date_diff dateadd datesub date_trunc datetrunc divide
    empty endswith equals extractall extractallgroups formatdatetime formatreadablequantity formatreadablesize
    fromunixtimestamp generateuuidv4 grouparray groupuniqarray groupbitand groupbitor has hasall hasany hex if ifnotfinite
    ilike indexof intdiv intdivorzero isfinite isinfinite isnan isnotnull jsonextract jsonextractarrayraw jsonextractbool
    jsonextractfloat jsonextractint jsonextractkeys jsonextractraw jsonextractstring jsonextractuint jsonhas jsonlength
    jsontype length lengthutf8 like lowerutf8 mapkeys mapvalues match minus modulo multiif multiply notempty
    notequals nullif parsedatetime parsedatetimebesteffort parsedatetimebesteffortornull plus positioncaseinsensitive
    quantile quantileexact quantiles rand range replaceall replaceone replaceregexpall replaceregexpone
    simplelinearregression siphash64 skewpop kurtpop splitbychar splitbyregexp splitbystring
    startswith stddevpop stddevsamp subtractdays subtractmonths substringutf8 sumif sumkahan summap
    timeslot toboolean todate todateornull todate32 todatetime todatetimeornull todatetime64 today todayofmonth
    todayofweek todayofyear todecimal32 todecimal64 todecimal128 tofloat32 tofloat64 tofloat64ornull tofloat64orzero
    tohour toint8 toint16 toint32 toint64 toint64ornull toint64orzero toisoweek tojsonstring tolastdayofmonth tominute tomonday
    tomonth tonullable toquarter torelativedaynum tosecond tostartofday tostartoffifteenminutes tostartoffiveminutes
    tostartofhour tostartofinterval tostartofminute tostartofmonth tostartofquarter tostartofweek tostartofyear tostring
    totimezone totypename touint8 touint16 touint32 touint64 tounixtimestamp toweek toyear toyyyymm toyyyymmdd toyearweek
    topk transform trimboth trimleft trimright tupleelement uniq uniqcombined uniqexact uniqhll12 unhex upperutf8
    varpop varsamp visitparamextractstring windowfunnel yesterday
""")

_BY_DIALECT: dict[str, frozenset[str]] = {
    "postgres": _POSTGRES,
    "redshift": _POSTGRES | _REDSHIFT,
    "mysql": _MYSQL,
    "sqlite": _SQLITE,
    "duckdb": _DUCKDB,
    "tsql": _TSQL,
    "oracle": _ORACLE,
    "snowflake": _SNOWFLAKE,
    "bigquery": _BIGQUERY,
    "trino": _TRINO,
    "presto": _TRINO,
    "databricks": _DATABRICKS,
    "clickhouse": _CLICKHOUSE,
}

# Namespaces of built-in functions. A call into any other schema runs code a user wrote there, also
# when it shares its name with a built-in one (app.lower(x)).
_BUILTIN_NAMESPACES = {
    "postgres": {"pg_catalog"},
    "redshift": {"pg_catalog"},
    "bigquery": {"safe", "net", "hll_count", "keys"},
}


@lru_cache(maxsize=32)
def _known(dialect: str | None) -> frozenset[str]:
    """Names sqlglot gives a type of their own in *dialect*. Quoted or qualified calls to them still
    parse as unknown ones."""
    return frozenset(name.lower() for name in Dialect.get_or_raise(dialect).parser_class.FUNCTIONS)


def is_safe(name: str, dialect: str | None) -> bool:
    """Whether *name* is a built-in function of *dialect* that only computes from its arguments."""
    listed = _BY_DIALECT.get(dialect or "")
    if listed is None:  # an engine without a list of its own gets what every listed one has
        listed = frozenset().union(*_BY_DIALECT.values())
    return name in _COMMON or name in listed or name.startswith(_SAFE_PREFIXES) or name in _known(dialect)


def is_builtin_namespace(qualifiers: list[str], dialect: str | None) -> bool:
    """Whether the names in front of a call leave it a built-in one. DuckDB writes a value there:
    ``city.upper()`` is ``upper(city)``."""
    return dialect == "duckdb" or set(qualifiers) <= _BUILTIN_NAMESPACES.get(dialect or "", set())
