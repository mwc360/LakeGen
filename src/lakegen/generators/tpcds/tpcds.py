from .._tpc._tpc_rs import _TPCrsGen
class TPCDSGen(_TPCrsGen):
    """
    This class is a multithreading wrapper of the rust-based TPC-DS data generator, `tpcgen-cli` (tpcgen-rs). It generates TPC-DS data in Parquet format
    based on the specified scale factor, target row group size in MB, and compression codec. Each table is partitioned into multiple parts based
    on its expected size at the given scale factor.

    Attributes
    ----------
    scale_factor : int
        The scale factor for the data generation, which determines the size of the generated dataset.
    target_folder_uri : str, optional
        The folder path where the generated Parquet data will be stored. A folder for each table will be created.
    target_row_group_size_mb : int
        The target size of row groups in megabytes for the generated Parquet files.
    compression: str, default="ZSTD(1)"
        Compression codec to use for the generated parquet files.
        Supports codecs: "UNCOMPRESSED", "SNAPPY", "GZIP(compression_level)", "BROTLI(compression_level)", "LZ4", "LZ4_RAW", "ZSTD(compression_level)"

    Methods
    -------
    run()
        Generates TPC-DS data in Parquet format based on the input scale factor and writes it to the target folder.
    """
    GEN_TYPE = 'tpcds'
    GEN_TABLE_REGISTRY = [
        'call_center', 'catalog_page', 'catalog_returns', 'catalog_sales', 'customer',
        'customer_address', 'customer_demographics', 'date_dim', 'household_demographics',
        'income_band', 'inventory', 'item', 'promotion', 'reason', 'ship_mode', 'store',
        'store_returns', 'store_sales', 'time_dim', 'warehouse', 'web_page', 'web_returns',
        'web_sales', 'web_site'
    ]
    # Measured with tpcgen-cli 4.0.0, ZSTD(1). Tables not listed are < 0.1GB at SF1000.
    SF1000_SIZE_GB_DICT = {
        'store_sales': 120.3,
        'catalog_sales': 98.3,
        'web_sales': 45.7,
        'store_returns': 14.6,
        'catalog_returns': 9.7,
        'web_returns': 5.0,
        'inventory': 2.6,
        'customer': 0.55,
    }
