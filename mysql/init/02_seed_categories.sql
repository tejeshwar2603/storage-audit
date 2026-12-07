-- Category reference data. Add rows here (or directly in the DB) to change how files are classified.
-- The scanner reads this mapping from the DB at start-up, so no code change is needed.

INSERT IGNORE INTO file_categories (category_name, description) VALUES
 ('Documents',     'Word, text, PDF, markdown'),
 ('Spreadsheets',  'Excel / ODS'),
 ('Presentations', 'PowerPoint / ODP'),
 ('Images',        'Photos and graphics'),
 ('Video',         'Video files'),
 ('Audio',         'Audio files'),
 ('Archives',      'Compressed / packed files'),
 ('Code',          'Source code and scripts'),
 ('Data',          'CSV, JSON, parquet, scientific data'),
 ('Databases',     'DB files and dumps'),
 ('Logs',          'Log files (incl. rotated)'),
 ('Temp',          'Temp, backup, swap, core dumps'),
 ('Binaries',      'Executables and libraries'),
 ('Disk Images',   'ISO / VM disks'),
 ('No Extension',  'Files without an extension'),
 ('Other',         'Anything not mapped');

INSERT IGNORE INTO extension_category_map (extension, category_id)
SELECT e.ext, c.category_id FROM (
  SELECT 'doc' ext,'Documents' cat UNION ALL SELECT 'docx','Documents' UNION ALL SELECT 'txt','Documents'
  UNION ALL SELECT 'pdf','Documents' UNION ALL SELECT 'md','Documents' UNION ALL SELECT 'rtf','Documents'
  UNION ALL SELECT 'odt','Documents'
  UNION ALL SELECT 'xls','Spreadsheets' UNION ALL SELECT 'xlsx','Spreadsheets' UNION ALL SELECT 'xlsm','Spreadsheets'
  UNION ALL SELECT 'ods','Spreadsheets'
  UNION ALL SELECT 'ppt','Presentations' UNION ALL SELECT 'pptx','Presentations' UNION ALL SELECT 'odp','Presentations'
  UNION ALL SELECT 'jpg','Images' UNION ALL SELECT 'jpeg','Images' UNION ALL SELECT 'png','Images'
  UNION ALL SELECT 'gif','Images' UNION ALL SELECT 'bmp','Images' UNION ALL SELECT 'tif','Images'
  UNION ALL SELECT 'tiff','Images' UNION ALL SELECT 'svg','Images' UNION ALL SELECT 'webp','Images'
  UNION ALL SELECT 'mp4','Video' UNION ALL SELECT 'mkv','Video' UNION ALL SELECT 'avi','Video'
  UNION ALL SELECT 'mov','Video' UNION ALL SELECT 'wmv','Video' UNION ALL SELECT 'webm','Video'
  UNION ALL SELECT 'mp3','Audio' UNION ALL SELECT 'wav','Audio' UNION ALL SELECT 'flac','Audio'
  UNION ALL SELECT 'aac','Audio' UNION ALL SELECT 'ogg','Audio'
  UNION ALL SELECT 'zip','Archives' UNION ALL SELECT 'tar','Archives' UNION ALL SELECT 'gz','Archives'
  UNION ALL SELECT 'tgz','Archives' UNION ALL SELECT 'tar.gz','Archives' UNION ALL SELECT 'bz2','Archives'
  UNION ALL SELECT 'tar.bz2','Archives' UNION ALL SELECT 'xz','Archives' UNION ALL SELECT 'tar.xz','Archives'
  UNION ALL SELECT '7z','Archives' UNION ALL SELECT 'rar','Archives' UNION ALL SELECT 'zst','Archives'
  UNION ALL SELECT 'py','Code' UNION ALL SELECT 'java','Code' UNION ALL SELECT 'c','Code'
  UNION ALL SELECT 'cpp','Code' UNION ALL SELECT 'h','Code' UNION ALL SELECT 'js','Code'
  UNION ALL SELECT 'ts','Code' UNION ALL SELECT 'go','Code' UNION ALL SELECT 'sh','Code'
  UNION ALL SELECT 'pl','Code' UNION ALL SELECT 'rb','Code' UNION ALL SELECT 'html','Code'
  UNION ALL SELECT 'css','Code' UNION ALL SELECT 'yaml','Code' UNION ALL SELECT 'yml','Code'
  UNION ALL SELECT 'xml','Code' UNION ALL SELECT 'ipynb','Code' UNION ALL SELECT 'groovy','Code'
  UNION ALL SELECT 'csv','Data' UNION ALL SELECT 'tsv','Data' UNION ALL SELECT 'json','Data'
  UNION ALL SELECT 'parquet','Data' UNION ALL SELECT 'avro','Data' UNION ALL SELECT 'h5','Data'
  UNION ALL SELECT 'hdf5','Data' UNION ALL SELECT 'nc','Data' UNION ALL SELECT 'npy','Data'
  UNION ALL SELECT 'pkl','Data' UNION ALL SELECT 'dat','Data'
  UNION ALL SELECT 'db','Databases' UNION ALL SELECT 'sqlite','Databases' UNION ALL SELECT 'sql','Databases'
  UNION ALL SELECT 'dmp','Databases' UNION ALL SELECT 'mdb','Databases' UNION ALL SELECT 'ibd','Databases'
  UNION ALL SELECT 'log','Logs' UNION ALL SELECT 'out','Logs' UNION ALL SELECT 'err','Logs'
  UNION ALL SELECT 'trc','Logs'
  UNION ALL SELECT 'tmp','Temp' UNION ALL SELECT 'temp','Temp' UNION ALL SELECT 'bak','Temp'
  UNION ALL SELECT 'old','Temp' UNION ALL SELECT 'swp','Temp' UNION ALL SELECT 'swo','Temp'
  UNION ALL SELECT 'cache','Temp' UNION ALL SELECT 'part','Temp' UNION ALL SELECT 'crdownload','Temp'
  UNION ALL SELECT 'exe','Binaries' UNION ALL SELECT 'bin','Binaries' UNION ALL SELECT 'so','Binaries'
  UNION ALL SELECT 'o','Binaries' UNION ALL SELECT 'a','Binaries' UNION ALL SELECT 'jar','Binaries'
  UNION ALL SELECT 'dll','Binaries' UNION ALL SELECT 'rpm','Binaries' UNION ALL SELECT 'deb','Binaries'
  UNION ALL SELECT 'iso','Disk Images' UNION ALL SELECT 'img','Disk Images' UNION ALL SELECT 'qcow2','Disk Images'
  UNION ALL SELECT 'vmdk','Disk Images' UNION ALL SELECT 'vdi','Disk Images' UNION ALL SELECT 'ova','Disk Images'
  UNION ALL SELECT 'vhd','Disk Images' UNION ALL SELECT 'vhdx','Disk Images'
) e JOIN file_categories c ON c.category_name = e.cat;
