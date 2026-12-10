# LakeGen
[![PyPI Release](https://img.shields.io/pypi/v/lakegen)](https://pypi.org/project/lakegen/)
[![PyPI Downloads](https://img.shields.io/pepy/dt/lakegen.svg?label=PyPI%20Downloads)](https://pypi.org/project/lakegen/)

🌊 LakeGen a Python library for quickly generating data for testing lakehouse architectures, benchmarking, and demos.

### Data Generation
- **TPC-H** and **TPC-DS** data generation is provided via the [tpcgen-rs](https://github.com/datafusion-contrib/tpcgen-rs) project (`tpcgen-cli`). The project is currently about 10x+ faster than the next closest method of generating TPC datasets. LakeGen splits each table into multiple files sized for the scale factor and defaults to targeting 128MB row groups, configurable via the `target_row_group_size_mb` parameter of both the TPC-H and TPC-DS generator classes.

    _The below are TPC-H generation runtimes on a 64 v-core VM writing to OneLake. Scale factors below 1000 can easily be generated on a 2 v-core machine._
    | Scale Factor | Duration (hh:mm:ss)|
    |:------------:|:------------------:|
    | 1            | 00:00:04           |
    | 10           | 00:00:09           |
    | 100          | 00:01:09           |
    | 1000         | 00:07:15           |
    | 10000        | 01:10:03 (run with multithreading disabled ) |
    
- **ClickBench** data is downloaded directly from the Clickhouse host site.
- **Shipments** is a generator to produce high volume shipment and scan events for streaming use cases. The generator currently writes JSON files to your storage of choice. Message brokers like EventHub and Kafka will be supported soon. 

#### TPC-H Data Generation
```python
%pip install lakegen[tpch]

from lakegen import TPCHGen

datagen = TPCHGen(
    scale_factor=1,
    target_folder_uri='/lakehouse/default/Files/tpch_sf1'
)
datagen.run()
```

#### TPC-DS Data Generation
```python
%pip install lakegen[tpcds]

from lakegen import TPCDSGen

datagen = TPCDSGen(
    scale_factor=1,
    target_folder_uri='/lakehouse/default/Files/tpcds_sf1'
)
datagen.run()
```

_Notes:_
- TPC-H datasets are generated extremely fast (i.e. SF1000 in 10 minutes on an 64-vCore machine).
- On Databricks, write to a Unity Catalog Volume path, e.g. `target_folder_uri='/Volumes/<catalog>/<schema>/<volume>/tpcds_sf1'`.
- The ClickBench dataset (only 1 size) should download with partitioned files in ~ 1 minute and ~ 6 minutes as a single file.

#### McMillan Industrial Group - Kafka/EventHub Support
The McMillan Industrial Group generator now supports writing data to Kafka/EventHub endpoints in addition to JSON and Parquet files. Configure output types per table using the `output_type_map` parameter.

```python
from lakegen.generators.mcmillan_industrial_group import McMillanDataGen

# Kafka connection string (EventHub format)
connection_string = "Endpoint=sb://namespace.servicebus.windows.net/;SharedAccessKeyName=key;SharedAccessKey=value;EntityPath=topic"

# Configure mixed outputs: some tables to Kafka, others to files
output_type_map = {
    "shipment": "kafka",
    "order": "kafka",
    "customer": "json",
    "item": "parquet",
}

gen = McMillanDataGen(
    target_folder_uri="./output",  # For file outputs
    kafka_connection_string=connection_string,  # For Kafka outputs
    output_type_map=output_type_map,
    concurrenct_threads=2,
    max_events_per_second=100
)

gen.start()
```

Each table writes to a Kafka topic named after the table (e.g., `shipment` → topic `shipment`). Messages contain batches of records in JSON format with metadata wrapper.

**Important Notes:**
- **EventHub Compatibility**: The Kafka writer auto-detects the API version for proper EventHub compatibility. This prevents message corruption when reading from EventHub.
- **Single Topic**: When using EventHub, all messages are sent to the `EntityPath` topic from the connection string. The table name is preserved in the message metadata (`recordType` field).
- **Message Size Limits**: Large batches are automatically split into 100-record chunks to respect EventHub's 1MB message size limit.
- **Batch Metadata**: Each message includes `batchIndex`, `batchSize`, and `totalRecords` fields for reassembly downstream.