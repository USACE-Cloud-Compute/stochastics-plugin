FROM gradle@sha256:c2dcd275468f917a02cc5d18246ea2837cd7cdbddbe1da4106607495b9d3d572 AS sdk
COPY sdk /sdk
WORKDIR /sdk
RUN gradle shadowJar --no-daemon

FROM gradle@sha256:4c6efa1d6a79c15a6a03f8396f0779f294a647ee75d325ae159fef9c778e35ad AS build
USER root
RUN apt-get update && apt-get install -y --no-install-recommends libxrender1 libxtst6 libxi6 libfreetype6 libgfortran5 libfontconfig1 && rm -rf /var/lib/apt/lists/*
COPY hec-hms.tar.gz /tmp/hms.tar.gz
RUN mkdir /HEC-HMS-4.13-beta.6 && tar -xzf /tmp/hms.tar.gz -C /HEC-HMS-4.13-beta.6 --strip-components=1
COPY --from=sdk /sdk/build/libs/cc-java-sdk-1.0.0-all.jar /workspaces/hms-runner/deps/cc-java-sdk-1.0.0-all.jar
COPY runner /workspaces/hms-runner
WORKDIR /workspaces/hms-runner
RUN gradle jar --no-daemon
ENV HMS_HOME=/HEC-HMS-4.13-beta.6
ENV LD_LIBRARY_PATH=/HEC-HMS-4.13-beta.6/bin/gdal:/HEC-HMS-4.13-beta.6/bin
ENV GDAL_DATA=/HEC-HMS-4.13-beta.6/bin/gdal/gdal-data
ENV PROJ_LIB=/HEC-HMS-4.13-beta.6/bin/gdal/proj
ENTRYPOINT ["java", "-Djava.library.path=/HEC-HMS-4.13-beta.6/bin/gdal:/HEC-HMS-4.13-beta.6/bin", "-jar", "/workspaces/hms-runner/build/libs/hms-runner-0.0.1.jar"]
